"""
Embedding Service - Tạo embeddings cho RAG
"""

import ollama
from typing import List


class EmbeddingService:
    """Service để tạo embeddings"""
    
    def __init__(
        self,
        model: str = "nomic-embed-text",
        base_url: str = "http://localhost:11434"
    ):
        self.model = model
        self.client = ollama.Client(host=base_url)
    
    def embed(self, text: str) -> List[float]:
        """Tạo embedding cho một text"""
        response = self.client.embeddings(
            model=self.model,
            prompt=text
        )
        return response['embedding']
    
    def batch_embed(self, texts: List[str]) -> List[List[float]]:
        """Tạo embeddings cho nhiều texts"""
        results = []
        for text in texts:
            embedding = self.embed(text)
            results.append(embedding)
        return results


# Test
if __name__ == "__main__":
    print("=== Test Embedding Service ===")
    embed = EmbeddingService()
    vector = embed.embed("Xin chào")
    print(f"Dimension: {len(vector)}")