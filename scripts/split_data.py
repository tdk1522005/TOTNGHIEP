"""
Split Data Script - Chia dataset thành train/dev/test
"""

import json
import random
from typing import Tuple

def split_dataset(
        samples: list,
        train_ratio: float = 0.7,
        dev_ratio: float = 0.15,
        test_ratio: float = 0.15,
        seed: int = 42
) -> Tuple[list, list, list]:
    """
        Chia dataset thành train/dev/test
        
        Args:
            samples: Danh sách mẫu
            train_ratio: Tỷ lệ train (mặc định 70%)
            dev_ratio: Tỷ lệ dev (mặc định 15%)
            test_ratio: Tỷ lệ test (mặc định 15%)
            seed: Random seed để reproduce
        
        Returns:
            (train_set, dev_set, test_set)
        """
    assert train_ratio + dev_ratio + test_ratio == 1.0, "Tổng tỷ lệ phải bằng 1"
    random.seed(seed)
    samples_copy = samples.copy()
    random.shuffle(samples_copy)
    
    total = len(samples_copy)
    train_size = int(total * train_ratio)
    dev_size = int(total * dev_ratio)
    
    train_set = samples_copy[:train_size]
    dev_set = samples_copy[train_size:train_size + dev_size]
    test_set = samples_copy[train_size + dev_size:]
    
    return train_set, dev_set, test_set
def stratified_split_by_intent(samples: list, train_ratio: float = 0.7) -> Tuple[list, list]:
    """
    Chia theo từng intent (đảm bảo mỗi intent có đủ trong train/test)
    
    Args:
        samples: Danh sách mẫu
        train_ratio: Tỷ lệ train
    
    Returns:
        (train_set, test_set)
    """
    random.seed(42)
    
    # Gom nhóm theo intent
    intent_groups = {}
    for sample in samples:
        intent = sample.get("intent", "unknown")
        if intent not in intent_groups:
            intent_groups[intent] = []
        intent_groups[intent].append(sample)
    
    train_set = []
    test_set = []
    
    # Chia mỗi intent riêng
    for intent, group in intent_groups.items():
        random.shuffle(group)
        split_idx = int(len(group) * train_ratio)
        train_set.extend(group[:split_idx])
        test_set.extend(group[split_idx:])
    
    return train_set, test_set

def main():
    # Đọc dataset đã dedup
    with open("data/generated_dataset.json", "r", encoding="utf-8") as f:
        dataset = json.load(f)
    
    samples = dataset["samples"]
    
    print(f"Tổng số mẫu: {len(samples)}")
    
    # === Cách 1: Random split ===
    print("\n=== Cách 1: Random Split ===")
    train, dev, test = split_dataset(samples)
    print(f"Train: {len(train)} ({len(train)/len(samples)*100:.1f}%)")
    print(f"Dev: {len(dev)} ({len(dev)/len(samples)*100:.1f}%)")
    print(f"Test: {len(test)} ({len(test)/len(samples)*100:.1f}%)")
    
    # === Cách 2: Stratified split ===
    print("\n=== Cách 2: Stratified Split (theo intent) ===")
    train2, test2 = stratified_split_by_intent(samples, train_ratio=0.7)
    print(f"Train: {len(train2)} ({len(train2)/len(samples)*100:.1f}%)")
    print(f"Test: {len(test2)} ({len(test2)/len(samples)*100:.1f}%)")
    
    # === Thống kê theo intent ===
    print("\n=== Thống kê theo intent ===")
    for intent in ["change_payment_address", "request_invoice", "renew_contract", "technical_support"]:
        count = len([s for s in samples if s.get("intent") == intent])
        train_count = len([s for s in train2 if s.get("intent") == intent])
        test_count = len([s for s in test2 if s.get("intent") == intent])
        print(f"{intent}: {count} mẫu (train: {train_count}, test: {test_count})")
    
    # Lưu split
    split_data = {
        "split_method": "stratified_by_intent",
        "train_ratio": 0.7,
        "total": len(samples),
        "train": train2,
        "test": test2
    }
    
    with open("data/splits.json", "w", encoding="utf-8") as f:
        json.dump(split_data, f, ensure_ascii=False, indent=2)
    
    print("\nĐã lưu vào data/splits.json")

if __name__ == "__main__":
    main()