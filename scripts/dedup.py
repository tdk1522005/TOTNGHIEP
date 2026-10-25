"""
Deduplication Script - Loại bỏ các mẫu trùng lặp
"""

import json
import hashlib
from typing import List, Dict, Set

def compute_hash(text: str) -> str:
    """Tạo hash từ text để so sánh"""
    return hashlib.md5(text.lower().strip().encode()).hexdigest()

def find_duplicates(samples: List[Dict]) -> Dict[str, List[Dict]]:
    """Tìm các mẫu trùng lặp"""
    hash_to_samples = {}

    for sample in samples:
        text_hash = compute_hash(sample["text"])
        if text_hash not in hash_to_samples:
            hash_to_samples[text_hash] = []
        hash_to_samples[text_hash].append(sample)

    # Chỉ giữ lại những hash có nhiều hơn 1 mẫu
    duplicates = {k: v for k, v in hash_to_samples.items() if len(v) > 1}
    return duplicates

def remove_duplicates(samples: List[Dict], keep_first: bool = True) -> List[Dict]:
    """Loại bỏ các mẫu trùng lặp"""
    seen_hashes: Set[str] = set()
    unique_samples = []

    # Sắp xếp để quyết định giữ mẫu nào
    if not keep_first:
        samples = sorted(samples, key=lambda x: x["id"])

    for sample in samples:
        text_hash = compute_hash(sample["text"])
        if text_hash not in seen_hashes:
            seen_hashes.add(text_hash)
            unique_samples.append(sample)

    return unique_samples

def main():
    with open("data/generated_dataset.json", "r", encoding="utf-8") as f:
        dataset = json.load(f)

    samples = dataset["samples"]
    total_before = len(samples)

    # Tìm duplicates
    duplicates = find_duplicates(samples)

    print(f"Tổng số mẫu trước: {total_before}")
    print(f"Số nhóm duplicates: {len(duplicates)}")

    if duplicates:
        print("\nCac mẫu trùng lặp:")
        for hash_val, dup_samples in duplicates.items():
            print(f" - {len(dup_samples)} mẫu: {dup_samples[0]["id"]}...")

    # Loại bỏ duplicates
    unique_samples = remove_duplicates(samples)
    total_after = len(unique_samples)

    print(f"\nTong số mẫu sau dedup: {total_after}")
    print(f"Đã loại bỏ: {total_before - total_after} mẫu")

    # Lưu lại
    dataset["samples"] = unique_samples
    dataset["total_samples"] = total_after
    dataset["dedup_applied"] = True

    with open("data/generated_dataset.json", "w", encoding="utf-8") as f:
        json.dump(dataset, f, ensure_ascii=False, indent=2)
        
    print("\nĐã cập nhật data/generated_dataset.json")

if __name__ == "__main__":
    main()  