"""
P7c - Stress test bằng LLM (sinh mẫu mơ hồ) + kappa.

VÌ SAO: dataset_2000 sinh bằng TEMPLATE (deterministic). Mẫu stress ở đó
vẫn "gần chuẩn". Stress test thật phải có mẫu do LLM SINH TỰ DO (mơ hồ,
lủng củng, nhiều ý, sai chính tả kiểu người viết thật). Ollama (chạy trên
máy user) sinh N email hosting support kiểu Việt; rồi so 3 nhãn:
  * rules (P0+P3, deterministic - ĐƯỜNG CHUẨN)
  * Jev   (majority vote nếu có key - LLM arm)
  * gold  (1 người đánh tay trong bảng CSV - gần gold nhất có được)
và đo Cohen's kappa (rules-gold, Jev-gold, rules-Jev) trên MẪU MƠ HỒ.

KẾT LUẬN DỰ KI VỌNG (ghi trong luận văn khi có số): trên mẫu thật sự mơ
hồ, kappa giảm so với dataset_2000 (0.735) -> càng chứng minh thiết kế
"rules quyết, LLM đọc + bắt buộc clarify khi thiếu thông tin" là đúng.

CHẾ ĐỘ (không bịa số - tuân thủ A: thiếu credential chỉ chặn, không mock):
  (mặc định)   sinh N mẫu bằng Ollama + đánh rules + Jev (nếu có key)
               + xuất bảng chấm CSV. Ollama không chạy -> LỖI RÕ, dừng.
  --skip-gen   chạy lại BƯỚC ĐÁNH trên file mẫu đã sinh (không gọi Ollama).
  --gold-csv X đọc bảng CSV đã chấm tay -> tính kappa (gold-rules,
               gold-Jev) + độ chính xác. Chưa chấm -> không có số,
               script chỉ nhắc, KHÔNG bịa.

Chạy:  python -m scripts.stress_llm_p7 --n 30
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.services.decisions import JevArm                       # noqa: E402
from src.services.intent_router import classify_by_rules        # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "dataset_2000"
SAMPLES = DATA / "stress_llm_p7.json"
GOLD_CSV = DATA / "stress_llm_p7_gold.csv"

# Các "độc tố" để LLM sinh mẫu khó (thật, kiểu người viết)
_STYLES = [
    "viết ngắn ngủn, bỏ qua nhiều từ, hay bỏ dấu chính tả",
    "nhiều ý cùng lúc (vừa báo sự cố, vừa hỏi mua thêm, vừa phàn nàn)",
    "giọng giận dữ, nói vòng vo, trộn trong lẫn ngoài phạm vi",
    "thiếu thông tin chủ chốt (không nói tên miền/hợp đồng), đòi xử lý gấp",
    "nói lắp bắp, viết kiểu chat, ký tự thừa, chữ tắt",
]

# LƯU Ý: KHÔNG chứa cặp dấu { } trong chuỗi prompt (tránh .format() bị
# KeyError khi prompt nhắc đến JSON - bug 10/11). Mô tả cấu trúc bằng
# chữ thường.
# BUG 11/11 (ô nhiễm P7c): qwen2.5:3b VIẾT JSON RẤT CHẢY (thiếu ngoặc,
# lẫn fragment) -> parser nhặt cả '"style": ...' làm mẫu email. Đổi sang
# PLAIN TEXT + phân cách '---' (3B viết dạng này ổn định hơn nhiều) và
# VALIDATION chống fragment (từ chối mẫu bắt đầu bằng '"', '{', chứa "style":).
_PROMPT = (
    "Viết {n} email RẤT NGẮN (1-3 câu) của KHÁCH HÀNG gửi bộ phận hỗ trợ "
    "hosting website, tiếng Việt, phong cách: {style}. Mỗi email KHÁC NHAU, "
    "có tên miền bịa dạng webNN.vn hoặc hợp đồng HD-NNN, đọc VẸN như người "
    "viết thật (chữ tắt, bỏ dấu, lủng củng). Cách trình bày: mỗi email "
    "ngay 1 dòng, email kế tiếp nằm sau 1 dòng gồm đúng 3 gạch '---'. "
    "KHÔNG đánh số, KHÔNG giải thích, KHÔNG viết thêm chữ nào khác."
)


# ------------------------------------------------------------- utils
def _rule_labels(text: str) -> List[str]:
    """P0+P3: tập intent (loại unknown)."""
    from src.services.multi_intent import classify_segments
    return [i for i in classify_segments(text).intents if i != "unknown"]


_JSONISH = re.compile(r'("style"\s*:|"text"\s*:|^\s*["\[{])')


def _valid_sample(txt: str) -> bool:
    """MẪU HỢP LỆ: phải đọc như EMAIL, không phải fragment JSON (bug 11/11)."""
    t = txt.strip()
    # dấu phân cách '---' lọt vào đầu mẫu (model viết '--- webNN.vn: ...')
    t = re.sub(r"^[-–—\s]{3,}", "", t).strip()
    if len(t) < 25 or len(t) > 400:
        return False
    if _JSONISH.match(t):        # "style":... / { / "text":... -> fragment
        return False
    low = t.lower()
    if low.startswith(("style", "email 1", "dưới đây", "đây là")):
        return False             # LLM đang NÓI CHUYỆN thay vì viết email
    return True


def _parse_ollama_items(out: str, style: str) -> List[Dict]:
    """Parse 2 định dạng (đủ tolerant cho LLM 3B):
    (1) PLAIN TEXT: mỗi email 1 dòng, phân cách bằng dòng '---' (chuẩn).
    (2) JSON (fallback): mảng object {text} nếu LLM vẫn viết JSON."""
    out = out.strip()
    # (2) JSON trước (nếu LLM trả đúng chuẩn)
    try:
        arr = json.loads(out)
        cands = []
        for it in (arr if isinstance(arr, list) else [arr]):
            if isinstance(it, str):
                cands.append(it)
            elif isinstance(it, dict):
                cands.append(it.get("text") or it.get("email") or "")
        items = [{"style": style, "text": c} for c in cands
                 if _valid_sample(c)]
        if items:
            return items
    except Exception:
        pass
    # (1) plain text: tách theo dòng '---'
    blocks = re.split(r"\n\s*-{2,}\s*\n", out)
    got = []
    for b in blocks:
        t = " ".join(l.strip() for l in b.splitlines() if l.strip())
        # bỏ các dòng LLM 'nói' (lời giải thích đầu/mối block ngắn)
        if _valid_sample(t):
            got.append({"style": style,
                        "text": re.sub(r"^[-–—\s]{3,}", "", t).strip()})
    return got


def _gen_by_ollama(n: int, settings) -> List[Dict]:
    """Sinh n mẫu mơ hồ qua Ollama (localhost). Không chạy -> lỗi RÕ.

    Bền vững (11/11): request NHỎ (3 mẫu/lượt, num_predict=800) để không
    overflow bộ nhớ context (500 do sinh 53 mẫu 1 lượt), TOLERATE lỗi từng
    request (giữ mẫu đã sinh), và LƯU CHECKPOINT sau mỗi lượt (chết giữa
    chừng không mất công - chạy lại --skip-gen).
    """
    base = settings.llm_base_url
    model = settings.llm_model
    url = f"{base}/api/generate"
    all_items: List[Dict] = []
    seen: set = set()
    failures = 0
    # tối đa 10 lượt x 3 mẫu = 30; mỗi style 1-2 lượt để đa dạng "độc tố"
    for i in range(12):
        if len(all_items) >= n:
            break
        style = _STYLES[i % len(_STYLES)]
        want = min(3, n - len(all_items))
        prompt = _PROMPT.format(n=want, style=style)
        body = json.dumps({
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {"num_predict": 500, "temperature": 0.9},
        }).encode("utf-8")
        req = urllib.request.Request(url, data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                out = json.loads(r.read())["response"].strip()
        except Exception as e:
            failures += 1
            print(f"  [Ollama] LỖI lượt {i + 1} ({type(e).__name__}: {e}) "
                  f"-> BỎ QUA, giữ {len(all_items)} mẫu đã có")
            if failures >= 3:
                break   # Ollama thực sự hỏng -> dừng sớm, không loop vô ích
            continue
        got = _parse_ollama_items(out, style)
        fresh = 0
        for it in got:
            key = it["text"].lower()
            if key not in seen:
                seen.add(key)
                all_items.append(it)
                fresh += 1
        # CHECKPOINT: lưu ngay mẫu đã có (chết/lỗi tiếp theo không mất)
        if all_items:
            SAMPLES.parent.mkdir(parents=True, exist_ok=True)
            SAMPLES.write_text(
                json.dumps(all_items, ensure_ascii=False, indent=2),
                encoding="utf-8")
        print(f"  [Ollama] lượt {i + 1}: {len(got)} mẫu, +{fresh} mới "
              f"(tổng {len(all_items)}/{n})")
    return all_items[:n]


def _load_samples() -> List[Dict]:
    if not SAMPLES.exists():
        print("KHÔNG có file mẫu đã sinh. Chạy chế độ sinh trước "
              "(không --skip-gen), hoặc bật Ollama rồi chạy lại.")
        sys.exit(1)
    return json.loads(SAMPLES.read_text(encoding="utf-8"))


def cohen_kappa(a: List[str], b: List[str]) -> Optional[float]:
    n = len(a)
    if n == 0:
        return None
    cats = sorted(set(a) | set(b))
    obs = sum(x == y for x, y in zip(a, b)) / n
    pa = Counter(a); pb = Counter(b)
    exp = sum(pa[c] / n * pb[c] / n for c in cats)
    if exp == 1.0:
        return 1.0
    return (obs - exp) / (1 - exp)


def write_gold_sheet(rows: List[Dict]) -> None:
    # utf-8-sig (BOM): Excel Windows mở CSV không rớt tiếng Việt (bug 11/11)
    with open(GOLD_CSV, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["id", "text", "style", "rules_labels",
                    "jev_label", "gold_labels"])
        for r in rows:
            w.writerow([r["id"], r["text"], r["style"],
                       ";".join(r.get("rules", [])),
                       r.get("jev") or "", ""])
    print(f"[P7c] bảng chấm -> {GOLD_CSV.name}. Chấm cột gold_labels "
          "(giá trị: order_purchase / tech_support / out_of_scope, "
          "nhiều ý dùng dấu ';', để trống nếu không có intent), "
          "rồi chạy:  python -m scripts.stress_llm_p7 "
          "--gold-csv data/dataset_2000/stress_llm_p7_gold.csv")


def _report(rows: List[Dict], args) -> int:
    """Tính kappa + độ chính xác từ nhãn có sẵn (rules/jev/gold)."""
    have_rules = [r for r in rows if "rules" in r]
    print(f"\n[P7c] {len(rows)} mẫu, rules: {len(have_rules)}, "
          f"jev: {sum(1 for r in rows if r.get('jev'))}, "
          f"gold: {sum(1 for r in rows if r.get('gold'))}")

    out: Dict[str, object] = {"n": len(rows)}

    # ---- kappa + accuracy với GOLD (nếu đã chấm)
    gold_rows = [r for r in rows if r.get("gold")]
    if not gold_rows:
        print("[P7c] CHƯA CÓ GOLD (chưa chấm CSV) -> KHÔNG có số "
              "kappa gold (không bịa). Chấm CSV rồi chạy lại --gold-csv.")
        return 1
    pairs_r = [(r["rules"] and ";".join(r["rules"]) or "", ";".join(r["gold"]))
               for r in gold_rows]
    out["kappa_rules_gold"] = cohen_kappa(*zip(*pairs_r)) if len(pairs_r) else None
    jev_pairs = [(r.get("jev") or "", ";".join(r["gold"]))
                 for r in gold_rows if r.get("jev")]
    if jev_pairs:
        out["kappa_jev_gold"] = cohen_kappa(*zip(*jev_pairs))
        out["kappa_jev_gold_note"] = ("jev là đơn nhãn, gold là tập - kappa "
                                      "cơ học; đọc như ước lượng thô, "
                                      "ghi rõ hạn chế")
    # accuracy (tập intent vs tập gold)
    ok_r = sum(1 for r in gold_rows
               if set(r["rules"]) == set(r["gold"]))
    out["acc_rules_vs_gold"] = ok_r / len(gold_rows)
    jr = [r for r in gold_rows if r.get("jev")]
    if jr:
        out["acc_jev_vs_gold"] = (sum(1 for r in jr if r["jev"] in r["gold"])
                                  / len(jr))
    out["note"] = ("gold do 1 NGƯỜI đánh (label tổng hợp, không phải gold "
                   "chuẩn độc lập) -> ghi rõ hạn chế trong luận văn")

    DATA.mkdir(parents=True, exist_ok=True)
    rpt = DATA / "stress_llm_p7_report.json"
    rpt.write_text(json.dumps(out, ensure_ascii=False, indent=2),
                   encoding="utf-8")

    for k in ("kappa_rules_gold", "kappa_jev_gold",
              "acc_rules_vs_gold", "acc_jev_vs_gold"):
        if k in out and out[k] is not None:
            print(f"[P7c] {k:20} = {out[k]:.3f}" if isinstance(out[k], float)
                  else f"[P7c] {k:20} = {out[k]}")
    print(f"[P7c] report -> {rpt.name}")
    return 0


# ------------------------------------------------------------- main
def _refresh_jev(settings, runs: int) -> int:
    """Re-score MẪU ĐÃ SINH bằng Jev GATED (cổng chống bịa label).

    Trước fix: đọc raw dec.label -> Jev bịa label trên email vô nghĩa
    (conf 0.06-0.43). Sau fix: chỉ nhận nhãn khi conf >= 0.7, còn lại None
    (= hỏi khách, KHÔNG đoán). Tốn request thật (runs lần/mẫu)."""
    from src.services.decisions import JevArm
    items = _load_samples()
    arm = JevArm(settings)
    if arm._guard():
        print(f"[P7c] Jev không chạy được: {arm._guard()} -> không re-score")
        return 1
    for it in items:
        votes, confs = [], []
        for r in range(runs):
            d = arm.classify_intent(it["text"],
                                    request_id=f"gatefix-{it['id']}-{r}")
            votes.append(JevArm.gated_label(d) if d.available else None)
            confs.append(d.confidence)
        votes = [v for v in votes if v]
        it["jev"] = (Counter(votes).most_common(1)[0][0] if votes else None)
        it["jev_conf"] = max((c for c in confs if c is not None), default=None)
        it["jev_gated"] = True
        it["jev_runs"] = [{"label": v, "conf": c}
                          for v, c in zip(votes, confs)]
    SAMPLES.write_text(json.dumps(items, ensure_ascii=False, indent=2),
                       encoding="utf-8")
    n_blocked = sum(1 for it in items if it.get("jev") is None)
    print(f"[P7c] re-score {len(items)} mau (Jev GATED): "
          f"{len(items) - n_blocked} giu label, {n_blocked} bi cong chan "
          "(None = hoi khach). Da cap nhat "
          f"{SAMPLES.name} (jev / jev_conf / jev_gated).")
    print("[P7c] tiep theo: python -m scripts.stress_llm_p7 "
          "--gold-csv data/dataset_2000/stress_llm_p7_gold.csv")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="P7c: stress LLM + kappa")
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--runs", type=int, default=3,
                   help="số lần Jev vote (majority) - tốn token")
    ap.add_argument("--skip-gen", action="store_true",
                   help="không gọi Ollama, dùng lại file mẫu đã sinh")
    ap.add_argument("--gold-csv", metavar="PATH",
                   help="đường dẫn CSV ĐÃ CHẤM TAY -> tính kappa gold")
    ap.add_argument("--refresh-jev", action="store_true",
                    help="re-score Jev GATED (cong chong bia label) tren mau da sinh - ton request; dung sau fix P7c")
    args = ap.parse_args(argv)

    from src.config import Settings
    settings = Settings()

    if args.refresh_jev:
        return _refresh_jev(settings, args.runs)

    # ---------- bước 1: MẪU ----------
    if args.gold_csv:
        rows = _load_samples()
        by_id = {}
        try:
            # utf-8-sig: đọc được cả CSV có BOM (Excel) lẫn không BOM (script sinh)
            for g in csv.DictReader(open(args.gold_csv, encoding="utf-8-sig")):
                by_id[g["id"]] = g
        except FileNotFoundError:
            print(f"Không tìm thấy {args.gold_csv}. Chấm bảng trước.")
            return 1
        for r in rows:
            g = by_id.get(r["id"], {})
            r["gold"] = [x.strip() for x in
                         (g.get("gold_labels") or "").split(";")
                         if x.strip()]
        return _report(rows, args)

    if args.skip_gen:
        items = _load_samples()
        print(f"[P7c] đọc lại {len(items)} mẫu đã sinh ({SAMPLES.name})")
    else:
        print(f"[P7c] sinh {args.n} mẫu mơ hồ bằng Ollama "
              f"({settings.llm_model} @ {settings.llm_base_url}) ...")
        try:
            items = _gen_by_ollama(args.n, settings)
        except Exception as e:
            print(f"[P7c] KHÔNG SINH ĐƯỢC MẪU: {type(e).__name__}: {e}")
            print("      Ollama phải CHẠY TRÊN MÁY USER: `ollama serve` "
                  f"+ `ollama pull {settings.llm_model}`, rồi chạy lại. "
                  "KHÔNG bịa mẫu.")
            return 1
        if not items:
            print("[P7c] Ollama trả về 0 mẫu hợp lệ (response không parse "
                  "được) -> chạy lại hoặc dùng model khác "
                  f"(.env: DATN_LLM_MODEL=...)")
            return 1
        if len(items) < args.n:
            print(f"[P7c] sinh được {len(items)}/{args.n} mẫu "
                  "(dùng số có - ghi rõ trong kết quả)")
    items = [{"id": f"SLP7-{i + 1:03d}", **it} for i, it in enumerate(items)]
    SAMPLES.write_text(json.dumps(items, ensure_ascii=False, indent=2),
                       encoding="utf-8")
    print(f"[P7c] {len(items)} mẫu -> {SAMPLES.name}")

    # ---------- bước 2: nhãn RULES + JEV ----------
    arm = JevArm(settings)
    jev_ok = arm._guard() is None
    for it in items:
        it["rules"] = _rule_labels(it["text"])
        if jev_ok:
            votes, confs = [], []
            for r in range(args.runs):
                d = arm.classify_intent(it["text"],
                                        request_id=f"p7c-{it['id']}-{r}")
                # CỔNG CHỐNG BỊA (P7c fix 11/11): chỉ nhận nhãn khi
                # confidence >= 0.7; thấp -> None (= hỏi khách, KHÔNG đoán).
                lab = JevArm.gated_label(d) if d.available else None
                votes.append(lab)
                confs.append(d.confidence)
            votes = [v for v in votes if v]
            it["jev"] = (Counter(votes).most_common(1)[0][0]
                         if votes else None)
            it["jev_conf"] = max([c for c in confs if c is not None],
                                 default=None)
            it["jev_runs"] = [{"label": v, "conf": c}
                              for v, c in zip(votes, confs)]
    print(f"[P7c] rules: {len(items)} | Jev: "
          + ("OK" if jev_ok else "KHÔNG (thiếu key) - bỏ qua, không bịa"))

    SAMPLES.write_text(json.dumps(items, ensure_ascii=False, indent=2),
                       encoding="utf-8")
    write_gold_sheet(items)
    # (đo tạm: kappa rules-vs-jev KHÔNG cần gold)
    if jev_ok and any(it.get("jev") for it in items):
        a = [";".join(it["rules"]) for it in items]
        b = [it.get("jev") or "" for it in items]
        kl = cohen_kappa(a, b)
        print(f"[P7c] kappa rules-vs-jev (mẫu LLM mơ hồ) = {kl}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
