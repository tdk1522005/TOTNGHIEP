"""Test P6 - dataset 2000 (sinh + dedup gate + splits) và eval_p6
(running guard: chỉ test split, E3 không key = available=false)."""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# ------------------------------------------------------------ gen
@pytest.mark.parametrize("n,dist", [(200, {"support": 60, "order": 60,
                                            "multi": 30, "oot": 20,
                                            "stress": 30})])
def test_gen_small_keeps_distribution_and_dedups(n, dist, tmp_path):
    out = tmp_path / "ds"
    subprocess.run([sys.executable, "-m", "scripts.gen_dataset_2000",
                    "--n", str(n), "--out", str(out), "--seed", "20261111"],
                   cwd=ROOT, check=True, capture_output=True)
    import json
    d = json.loads((out / "dataset.json").read_text(encoding="utf-8"))
    from collections import Counter
    cat = Counter(it["category"] for it in d["items"])
    total = len(d["items"])
    # phân phối: stress gộp các subclass (stress_* -> stress)
    for k, want in dist.items():
        if k == "stress":
            got = sum(v for ck, v in cat.items() if ck.startswith("stress"))
        else:
            got = cat.get(k, 0)
        assert got == want, f"{k}: {got} != {want}"
    # unique (dedup gate không để lọt bản trùng)
    texts = [it["text"] for it in d["items"]]
    assert len(texts) == len(set(texts)), "có bản trùng lọt qua dedup gate"
    # splits: disjoint, phủ đủ, stratified (mỗi split có đủ category)
    sp = json.loads((out / "splits.json").read_text(encoding="utf-8"))
    all_idx = sp["train"] + sp["eval"] + sp["test"]
    assert len(all_idx) == total
    assert len(set(all_idx)) == total, "splits phải disjoint"
    for sname in ("train", "eval", "test"):
        cats = {d["items"][i]["category"] for i in sp[sname]}
        assert "support" in cats and "order" in cats, \
            f"splits {sname} phải stratified (có support+order)"


def test_gen_deterministic_two_runs(tmp_path):
    """Chạy 2 lần cùng seed -> cùng dataset (reproducible requirement)."""
    outs = []
    for i in (1, 2):
        out = tmp_path / f"ds{i}"
        subprocess.run([sys.executable, "-m", "scripts.gen_dataset_2000",
                        "--n", "120", "--out", str(out), "--seed", "7"],
                       cwd=ROOT, check=True, capture_output=True)
        outs.append((out / "dataset.json").read_text(encoding="utf-8"))
    assert outs[0] == outs[1], "cùng seed phải ra dataset HẰNG NHAU"


# -------------------------------------------------------- eval_p6
def _ensure_dataset_2000():
    """eval_p6 đọc từ data/dataset_2000/; nếu chưa sinh thì sinh 1
    dataset NHỎ (n=600, ~10s) vào đúng đường đó (cùng seed ->
    reproducible). KHÔNG cần chạy gen full 2000 trong unit test."""
    import json
    ds = ROOT / "data" / "dataset_2000" / "dataset.json"
    sp = ROOT / "data" / "dataset_2000" / "splits.json"
    if not (ds.exists() and sp.exists()):
        subprocess.run(
            [sys.executable, "-m", "scripts.gen_dataset_2000",
             "--n", "600", "--seed", "20261111"],
            cwd=ROOT, check=True, capture_output=True)


def test_eval_p6_records_e3_unavailable_without_key(tmp_path, monkeypatch):
    """--no-jev -> E3 = available:false (KHÔNG BỊA số, 0 token dù có key);
    các arm offline (E0/E1/E2/E4) vẫn trả số + CI."""
    import json
    _ensure_dataset_2000()
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    out = tmp_path / "r"
    # --no-jev: test LUÔN chạy offline (không gọi Jev thật dù user có
    # key trong .env -> không tốn token, kết quả DETERMINISTIC).
    r = subprocess.run(
        [sys.executable, "-m", "scripts.eval_p6",
         "--n-bootstrap", "200", "--split", "test",
         "--out-dir", str(out), "--no-jev"],
        cwd=ROOT, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr[-2000:]
    rr = json.loads((out / "results_retrieval.json").read_text(encoding="utf-8"))
    # E3: KHÔNG BỊA số - thiếu key => available=false (không gán số);
    # có key => available=true + có số (2 nhánh đều hợp lệ, chỉ cấm "số vô căn cứ")
    e3 = rr["arms"]["E3"]
    if e3["available"]:
        assert 0.0 <= e3["recall_at5"]["mean"] <= 1.0
    else:
        assert "recall_at5" not in e3, "không available thì không được có số"
    for tag in ("E0", "E1", "E2", "E4"):
        a = rr["arms"][tag]
        assert a["available"] is True
        assert 0.0 <= a["recall_at5"]["mean"] <= 1.0
        lo, hi = a["recall_at5"]["ci95"]
        assert lo <= a["recall_at5"]["mean"] <= hi, "CI phải bọc mean"
    ri = json.loads((out / "results_intent.json").read_text(encoding="utf-8"))
    assert ri["n_items"] > 0 and 0.0 <= ri["exact_match"] <= 1.0
