"""
Step 3: Retrieval (RAG)
Tìm kiếm SOP, Rules, và thông tin liên quan từ knowledge base
"""

import json
import os
from typing import List, Dict, Optional
import re

from ..models.request import Request, Evidence
from ..services.llm_service import LLMService
from ..services.embedding_service import EmbeddingService

class RetrievalStep:
    """
    Step 3: Retrieval (RAG)
    
    - Tìm SOP tương ứng với workflow
    - Tìm business rules liên quan
    - Sử dụng hybrid search: BM25 + dense vector
    - Lấy top-k evidence
    """

    def __init__(
        self,
        llm_service: Optional[LLMService] = None,
        embedding_service: Optional[EmbeddingService] = None,
        top_k: int = 5
    ):
        self.name = "RetrievalStep"
        self.llm = llm_service or LLMService()
        self.embed = embedding_service or EmbeddingService()
        self.top_k = top_k
        
        # Load knowledge base
        self.sops = self._load_sops()
        self.rules = self._load_rules()
        self.sop_corpus = self._build_sop_corpus()
        
        # Load FAISS index (MỚI)
        self.faiss_index, self.indexed_corpus = self._load_faiss_index()

    def _load_sops(self) -> Dict:
        """Load tất cả SOPs từ data/sops/"""
        sops = {}
        sops_dir = "data/sops"

        if not os.path.exists(sops_dir):
            return sops

        for filename in os.listdir(sops_dir):
            if filename.endswith(".json"):
                filepath = os.path.join(sops_dir, filename)
                with open(filepath, "r", encoding="utf-8") as f:
                    sop = json.load(f)
                    workflow = sop.get("workflow", "")
                    sops[workflow] = sop

        return sops

    def _load_rules(self) -> Dict:
        """Load business rules"""
        rules_path = "data/rules/business_rules.json"

        if not os.path.exists(rules_path):
            return {}

        with open(rules_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def _build_sop_corpus(self) -> List[Dict]:
        corpus = []

        for workflow, sop in self.sops.items():
            corpus.append({
                "id": f"{workflow}_title",
                "workflow": workflow,
                "type": "sop_overview",
                "content": f"{sop.get("title", '')}: {sop.get('workflow', '')}",
                "metadata": {"workflow": workflow}
            })

            for step in sop.get("steps", []):
                corpus.append({
                    "id": f"{workflow}_step_{step["step"]}",
                    "workflow": workflow,
                    "type": "sop_step",
                    "content": f"Bước {step["step"]}: {step["name"]}. {step.get('description', '')}",
                    "metadata": {
                        "workflow": workflow,
                        "step": step["step"]
                    }
                })

            required = sop.get("required_fields", [])
            if required:
                corpus.append({
                    "id": f"{workflow}_required",
                    "workflow": workflow,
                    "type": "sop_required",
                    "content": f"Trường bắt buộc: {", ".join(required)}",
                    "metadata": {"workflow": workflow}
                })

        return corpus
    def _load_faiss_index(self):
        """Load FAISS index đã build sẵn"""
        try:
            import faiss
            import os
            
            index_path = "data/faiss_index/sop_index.faiss"
            corpus_path = "data/faiss_index/sop_corpus.json"
            
            if not os.path.exists(index_path):
                print("⚠️ Chưa có FAISS index. Chạy: python scripts/build_faiss_index.py")
                return None, []
            
            # Load index
            index = faiss.read_index(index_path)
            
            # Load corpus
            import json
            with open(corpus_path, "r", encoding="utf-8") as f:
                corpus = json.load(f)
            
            print(f"✅ Loaded FAISS index: {index.ntotal} vectors")
            return index, corpus
            
        except Exception as e:
            print(f"⚠️ Lỗi load FAISS index: {e}")
            return None, []
    def process(self, request: Request, intent_type: str = None) -> List[Evidence]:
        """
        Tìm evidence liên quan đến yêu cầu
        
        Args:
            request: Request object
            intent_type: Loại intent (change_payment_address, request_invoice, ...)
        
        Returns:
            Danh sách Evidence
        """
        if not intent_type:
            return []

        # Strategy 1: Direct lookup theo intent
        direct_evidence = self._direct_lookup(intent_type)

        # Strategy 2: Keyword search (BM25-like)
        keyword_evidence = self._keyword_search(request.raw_text, intent_type)

        # Strategy 3: Semantic search (nếu có embedding)
        semantic_evidence = []
        try:
            semantic_evidence = self._semantic_search(request.raw_text, intent_type)
        except Exception as e:
            print(f"Warning: Semantic search failed: {e}")

        # Merge và ranking
        all_evidence = direct_evidence + keyword_evidence + semantic_evidence

        # Loại bỏ trùng lặp
        unique_evidence = self._deduplicate_evidence(all_evidence)

        # Sort theo relevance_score
        unique_evidence.sort(key=lambda x: x.relevance_score, reverse=True)

        return unique_evidence[:self.top_k]

    def _direct_lookup(self, intent_type: str) -> List[Evidence]:
        """
        Tra cứu trực tiếp SOP theo intent
        """
        evidence_list = []

        if intent_type in self.sops:
            sop = self.sops[intent_type]

            # Thêm SOP overview
            evidence_list.append(Evidence(
                source="sop",
                content=f"{sop.get('title', '')}: {len(sop.get('steps', []))} bước",
                relevance_score=1.0,    # ← phải là relevance_score
                metadata={"workflow": intent_type, "type": "sop_overview"}
            ))

            # Thêm required fields
            required = sop.get("required_fields", [])
            if required:
                evidence_list.append(Evidence(
                    source="sop",
                    content=f"Trường bắt buộc cho workflow này: {', '.join(required)}",
                    relevance_score=0.95,
                    metadata={"workflow": intent_type, "type": "required_fields"}
                ))
        return evidence_list

    def _keyword_search(self, text: str, intent_type: str) -> List[Evidence]:
        """
        Tìm kiếm bằng keyword (BM25-like)
        """
        evidence_list = []
        text_lower = text.lower()

        for doc in self.sop_corpus:
            if doc["workflow"] != intent_type:
                continue

            content_lower = doc["content"].lower()

            # Tính điểm match đơn giản
            score = self._compute_keyword_score(text_lower, content_lower)

            if score > 0.1:
                evidence_list.append(Evidence(
                    source="sop",
                    content=doc["content"],
                    relevance_score=score,
                    metadata=doc["metadata"]
                ))
        return evidence_list

    def _compute_keyword_score(self, query: str, document: str) -> float:
        """
        Tính điểm keyword match (đơn giản)
        """
        # Tách thành các từ
        query_words = set(re.findall(r'\w+', query))
        doc_words = set(re.findall(r'\w+', document))

        if not query_words or not doc_words:
            return 0.0

        # Số từ khớp
        matched = query_words & doc_words

        # Điểm = tỷ lệ từ khớp
        return len(matched) / len(query_words) if query_words else 0.0

    def _semantic_search(self, text: str, intent_type: str, top_k: int = 3) -> List[Evidence]:
        """Tìm kiếm bằng FAISS"""
        import numpy as np
        
        if self.faiss_index is None:
            return []
        
        # 1. Tạo embedding cho query
        query_embedding = self.embed.embed(text)
        query_vec = np.array([query_embedding]).astype('float32')
        
        # 2. Search trong toàn bộ index
        k = min(top_k * 3, self.faiss_index.ntotal)  # Lấy nhiều hơn để filter
        distances, indices = self.faiss_index.search(query_vec, k)
        
        # 3. Filter theo intent_type
        evidence_list = []
        for dist, idx in zip(distances[0], indices[0]):
            if idx < 0 or idx >= len(self.indexed_corpus):
                continue
            
            doc = self.indexed_corpus[idx]
            
            # Chỉ lấy document cùng workflow
            if doc.get("workflow") != intent_type:
                continue
            
            # Chuyển distance thành similarity score (0-1)
            # Distance càng nhỏ → similarity càng cao
            similarity = 1.0 / (1.0 + float(dist))
            
            evidence_list.append(Evidence(
                source="sop",
                content=doc["content"],
                relevance_score=similarity,
                metadata=doc.get("metadata", {})
            ))
            
            if len(evidence_list) >= top_k:
                break
        
        return evidence_list

    def _deduplicate_evidence(self, evidence_list: List[Evidence]) -> List[Evidence]:
        """Loại bỏ evidence trùng lặp"""
        seen = set()
        unique = []

        for ev in evidence_list:
            key = ev.content
            if key not in seen:
                seen.add(key)
                unique.append(ev)
        return unique

# ============================================================================
# TEST
# ============================================================================

if __name__ == "__main__":
    print("=== Test Retrieval Step ===")
    from .input_step import InputStep

    step_retrieval = RetrievalStep()
    step_input = InputStep()

    #test case
    raw_text = "Tôi muốn thay đổi thông tin thanh toán cho hợp đồng HD-001"

    #step 1
    request = step_input.process(raw_text, source="test")
    print(f"\n[Step 1] Request: {request.raw_text}")

    #step 3
    print("\n[Step 3] Đang tìm evidence...")
    intent_type = "change_payment_address"
    evidence_list = step_retrieval.process(request, intent_type=intent_type)

    print(f"\nTìm được {len(evidence_list)} evidence:")
    for i, ev in enumerate(evidence_list, 1):
        print(f"\n[{i}] Score: {ev.relevance_score:.3f}")
        print(f"    Scource: {ev.source}")
        print(f"    Content: {ev.content}")
        print(f"    Metadata: {ev.metadata}")
