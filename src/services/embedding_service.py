"""
Embedding Service - Tạo embeddings cho RAG
"""

from typing import List

# ollama import LAZY: test offline (fake/jev) không cần package này (A28).


class EmbeddingService:
    """Service để tạo embeddings"""
    
    def __init__(
        self,
        model: str = "nomic-embed-text",
        base_url: str = "http://localhost:11434"
    ):
        self.model = model
        self.base_url = base_url
        self._client = None

    @property
    def client(self):
        """Tạo client Ollama khi cần (lazy) - không import/gọi mạng khi test fake."""
        if self._client is None:
            import ollama  # lazy import
            self._client = ollama.Client(host=self.base_url)
        return self._client
    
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

    def _search_embeddings(self, texts: List[str], role: str) -> List[List[float]]:
        if not texts:
            return []
        model_name = self.model.split(":", 1)[0].rsplit("/", 1)[-1]
        if model_name == "nomic-embed-text":
            texts = [f"search_{role}: {text}" for text in texts]
        return self.client.embed(model=self.model, input=texts)["embeddings"]

    def embed_query(self, text: str) -> List[float]:
        """Encode a search query using the model's retrieval instruction."""
        return self._search_embeddings([text], "query")[0]

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        """Encode all KB passages in a single batch."""
        return self._search_embeddings(texts, "document")


# Test
if __name__ == "__main__":
    print("=== Test Embedding Service ===")
    embed = EmbeddingService()
    vector = embed.embed("Xin chào")
    print(f"Dimension: {len(vector)}")
