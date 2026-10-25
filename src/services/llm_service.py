"""
LLM Service - Kết nối với Ollama
"""


import ollama
from typing import Optional, List, Dict, Any
import time

class LLMService:
    """Service để gọi LLM qua Ollama"""
    def __init__(
               self,
               model: str = "qwen2.5:3b",
               base_url: str = "http://localhost:11434",
               temperature: float = 0.1,
               timeout: int = 120
    ):
        self.model = model
        self.base_url = base_url
        self.temperature = temperature
        self.timeout = timeout

        self.client = ollama.Client(host=base_url)

    def generate(
        self,
        prompt: str,
        system: Optional[str] = None,
        temperature: Optional[float] = None
    ) -> str:
         """
        Gọi LLM để generate text
        
        Args:
            prompt: Prompt cho LLM
            system: System prompt (tùy chọn)
            temperature: Temperature cho generation (tùy chọn)
        
        Returns:
            Text được generate
        """
         start_time = time.time()
         options = {
             "temperature": temperature if temperature is not None else self.temperature,
             "timeout": self.timeout
         }
         messages = []
         if system:
             messages.append({"role": "system", "content": system})
         messages.append({"role": "user", "content": prompt})

         response = self.client.chat(
             model = self.model,
             messages=messages,
             options=options
         )
         elapsed = time.time() - start_time

         return response["message"]["content"]

    def extract_json(self, prompt: str, system: Optional[str] = None) -> Dict:
         """
        Gọi LLM và parse JSON response
        
        Args:
            prompt: Prompt cho LLM
            system: System prompt (tùy chọn)
        
        Returns:
            Dictionary được parse từ JSON
        """
         import json
         response = self.generate(prompt, system)

         try:
            # Thử parse trực tiếp
            return json.loads(response)
         except json.JSONDecodeError:
            # Tìm JSON trong markdown code block
            import re
            json_match = re.search(r'```json\s*(.*?)\s*```', response, re.DOTALL)
            if json_match:
                return json.loads(json_match.group(1))
            
            # Tìm bất kỳ JSON nào trong text
            json_match = re.search(r'\{.*\}', response, re.DOTALL)
            if json_match:
                return json.loads(json_match.group(0))
            
            raise ValueError(f"Không thể parse JSON từ response: {response}")

    def batch_generate(
        self,
        prompts: List[str],
        system: Optional[str] = None
    ) -> List[str]:
        """
        Gọi LLM cho nhiều prompts
        
        Args:
            prompts: Danh sách prompts
            system: System prompt (tùy chọn)
        
        Returns:
            Danh sách responses
        """
        results = []
        for i, prompt in enumerate(prompts):
            try:
                response = self.generate(prompt, system)
                results.append(response)
                print(f"[{i+1}/{len(prompts)}] Done")
            except Exception as e:
                print(f"[{i+1}/{len(prompts)}] Error: {e}")
                results.append("")
        return results
    def check_connection(self) -> bool:
        try:
            models = self.client.list()
            return True
        except Exception:
            return False


# ============================================================================
# TEST
# ============================================================================

if __name__ == "__main__":
    print("=== Test LLM Service")

    llm = LLMService()

    if llm.check_connection():
        print("✅ Kết nối Ollama thành công")
    else:
        print("❌ Không kết nối được Ollama")

    print("\nTest generate:")
    response = llm.generate("Xin chào, bạn tên gì?")
    print(f"Response: {response}")
    
    # Test embedding
    print("\nTest Embedding:")
    embed_service = EmbeddingService()
    vector = embed_service.embed("Xin chào")
    print(f"Embedding dimension: {len(vector)}")