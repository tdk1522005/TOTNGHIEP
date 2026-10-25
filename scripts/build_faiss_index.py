"""
Build FAISS Index - Tạo vector index cho SOP corpus
"""

import json
import os
import sys
import numpy as np

# Thêm path để import
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from src.services.embedding_service import EmbeddingService


def load_sop_corpus():
    """Load tất cả SOPs và tạo corpus"""
    corpus = []
    sops_dir = "data/sops"
    
    if not os.path.exists(sops_dir):
        print(f"❌ Không tìm thấy {sops_dir}")
        return corpus
    
    for filename in os.listdir(sops_dir):
        if not filename.endswith(".json"):
            continue
        
        filepath = os.path.join(sops_dir, filename)
        with open(filepath, "r", encoding="utf-8") as f:
            sop = json.load(f)
        
        workflow = sop.get("workflow", "")
        
        # Thêm title
        corpus.append({
            "id": f"{workflow}_title",
            "workflow": workflow,
            "type": "sop_overview",
            "content": f"{sop.get('title', '')}: {sop.get('workflow', '')}",
            "metadata": {"workflow": workflow}
        })
        
        # Thêm từng step
        for step in sop.get("steps", []):
            corpus.append({
                "id": f"{workflow}_step_{step['step']}",
                "workflow": workflow,
                "type": "sop_step",
                "content": f"Bước {step['step']}: {step['name']}. {step.get('description', '')}",
                "metadata": {"workflow": workflow, "step": step["step"]}
            })
        
        # Thêm required fields
        required = sop.get("required_fields", [])
        if required:
            corpus.append({
                "id": f"{workflow}_required",
                "workflow": workflow,
                "type": "sop_required",
                "content": f"Trường bắt buộc: {', '.join(required)}",
                "metadata": {"workflow": workflow}
            })
    
    return corpus


def build_faiss_index(corpus, embed_service):
    """
    Tạo FAISS index từ corpus
    """
    try:
        import faiss
    except ImportError:
        print("❌ Chưa cài faiss-cpu. Chạy: pip install faiss-cpu")
        return None, None
    
    # Tạo embeddings cho tất cả documents
    print(f"Đang tạo embeddings cho {len(corpus)} documents...")
    texts = [doc["content"] for doc in corpus]
    embeddings = embed_service.batch_embed(texts)
    
    # Chuyển sang numpy array
    embeddings_array = np.array(embeddings).astype('float32')
    
    # Dimension
    dimension = embeddings_array.shape[1]
    print(f"Embedding dimension: {dimension}")
    
    # Tạo FAISS index (sử dụng L2 distance)
    index = faiss.IndexFlatL2(dimension)
    index.add(embeddings_array)
    
    print(f"Đã thêm {index.ntotal} vectors vào index")
    
    return index, embeddings_array


def save_index(index, corpus, output_dir="data/faiss_index"):
    """Lưu FAISS index và corpus metadata"""
    os.makedirs(output_dir, exist_ok=True)
    
    # Lưu FAISS index
    import faiss
    faiss.write_index(index, os.path.join(output_dir, "sop_index.faiss"))
    
    # Lưu corpus metadata
    with open(os.path.join(output_dir, "sop_corpus.json"), "w", encoding="utf-8") as f:
        json.dump(corpus, f, ensure_ascii=False, indent=2)
    
    print(f"Đã lưu index vào {output_dir}")


def main():
    print("=== Build FAISS Index ===")
    
    # Load corpus
    corpus = load_sop_corpus()
    if not corpus:
        return
    
    print(f"Đã load {len(corpus)} documents")
    
    # Khởi tạo embedding service
    embed_service = EmbeddingService()
    
    # Build index
    index, embeddings = build_faiss_index(corpus, embed_service)
    
    if index is None:
        return
    
    # Save
    save_index(index, corpus)
    
    # Test search
    print("\n=== Test Search ===")
    query = "Tôi muốn thay đổi thông tin thanh toán"
    query_embedding = np.array([embed_service.embed(query)]).astype('float32')
    
    # Tìm top-3
    k = 3
    distances, indices = index.search(query_embedding, k)
    
    print(f"\nQuery: {query}")
    print(f"Top {k} results:")
    for i, (dist, idx) in enumerate(zip(distances[0], indices[0])):
        doc = corpus[idx]
        print(f"\n[{i+1}] Distance: {dist:.3f}")
        print(f"    ID: {doc['id']}")
        print(f"    Content: {doc['content']}")


if __name__ == "__main__":
    main()