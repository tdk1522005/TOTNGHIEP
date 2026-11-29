"""
P9: BANG SO TONG HOP (master table) - luon van, 1 bang duy nhat.

Doc TOAN BO tu JSON da co (0 token, deterministic):
  results_retrieval.json   -> E0-E4 (key: arms.E0.recall_at5 / mrr / available)
  results_intent.json      -> intent (key: exact_match / f1_mean / clarify_ok /
                              n_items) - sau patch P7d
  self_consistency_p7.json -> P7b (self_consistency_jev, agreement_rules_jev,
                              cohen_kappa_rules_vs_jev)
  jev_multi_p8.json        -> E5 (A/B/AB, key: results.<arm>.multi_only +
                              total_requests)
  jev_multi_sc_p8.json     -> E5c (LOI - F1 by A; ghi ly do, khong de truoc)
  error_analysis_p7.json   -> P7a (n_errors, by_root_cause)
  stress_llm_p7.json       -> P7c (moi au; kappa CHA co - gold CHA cham)

Moi dong co: (phan_vien, chi_so, gia_tri, n, lenh, ghi_chan).
KHONG bieu dien E5c la ket qua tot. P7c ghi 'doi cham' - khong bieu so.

CHAY: python -m scripts.master_table_p9
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "dataset_2000"
OUT = DATA / "master_table_p9.json"


def _load(name):
    f = DATA / name
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None


def build() -> dict:
    rows = []

    # ---- Retrieval E0-E4
    # results_retrieval.json: arms.E0.recall_at5 = {mean, ci95, n}
    # E3 (Jev THAT) bi ghi de boi lan chay --no-jev -> doc tu file tach rieng
    rr = _load("results_retrieval.json")
    e3f = _load("results_retrieval_e3_jev.json")
    if rr:
        arms = dict(rr.get("arms", {}))
        if e3f and e3f.get("available"):
            arms["E3"] = {"available": True, "label": e3f.get("label"),
                          "recall_at5": e3f["recall_at5"], "mrr": e3f["mrr"],
                          "fallback_ratio": e3f.get("fallback_ratio", 0.0)}
        n_ret = rr.get("n_retrieval_items", "?")
        for e in ("E0", "E1", "E2", "E3", "E4"):
            arm = arms.get(e)
            if not arm:
                continue
            if arm.get("available") is False:
                rows.append(("Retrieval", e, "KHONG CHAY (khong co so)",
                             str(n_ret),
                             "python -m scripts.eval_p6 --no-jev --n-bootstrap 1000",
                             "bat bien 1: thieu credential -> available=False"))
                continue
            rec = (arm.get("recall_at5") or {}).get("mean")
            mrr = (arm.get("mrr") or {}).get("mean")
            note = ""
            if e == "E1":
                note = "hash-proxy: chung minh co che, KHONG phai so nghien cuu"
            if e == "E3":
                fb = arm.get("fallback_ratio")
                note = ("Jev THAT, fallback=0.0 -> duoc trich dan"
                        if fb == 0.0 else f"Jev THAT, FALLBACK={fb} (KIEM TRA)")
            rows.append(("Retrieval", f"{e} recall@5 / MRR",
                         f"{rec:.3f} / {mrr:.3f}" if rec is not None
                         else "KHONG CO SO",
                         str(n_ret),
                         "python -m scripts.eval_p6 --no-jev --n-bootstrap 1000"
                         + (" (E3: bo --no-jev, can TYPESAFE_API_KEY)"
                            if e == "E3" else ""),
                         note))

    # ---- Intent (results_intent.json: exact_match/f1_mean/clarify_ok/n_items)
    ri = _load("results_intent.json")
    if ri:
        rows.append(("Intent (P3/P7d)", "exact / F1 / clarify_ok",
                     f"{ri.get('exact_match', 0):.3f} / "
                     f"{ri.get('f1_mean', 0):.3f} / "
                     f"{ri.get('clarify_ok', 0):.3f}",
                     f"test n={ri.get('n_items', '?')}",
                     "python -m scripts.eval_p6 --no-jev --n-bootstrap 1000",
                     "sau patch P7d (RC1+RC4+OOT-priority+ten mien)"))

    # ---- P7a error analysis (error_analysis_p7.json)
    err = _load("error_analysis_p7.json")
    if err:
        rc = err.get("by_root_cause", {})
        rows.append(("P7a error analysis",
                     f"{err.get('n_errors', '?')} loi -> {len(rc)} nhom RC",
                     "RC1+RC4 da patch (P7d); RC2+RC5 = xung dot nhan "
                     "(KHONG sua code - han che dataset); RC3+RC6 = gioi "
                     "han segmentation/inquiry (task rieng, chua sua)",
                     str(err.get("n_errors", "?")),
                     "python -m scripts.error_analysis_p7",
                     ""))

    # ---- P7b (self_consistency_p7.json)
    sc = _load("self_consistency_p7.json")
    if sc:
        rows.append(("P7b Jev self-consistency",
                     f"self-consistency {sc.get('self_consistency_jev', 0):.3f}",
                     f"agreement rules-Jev {sc.get('agreement_rules_jev', 0):.2f}; "
                     f"kappa {sc.get('cohen_kappa_rules_vs_jev', 0):.3f}; "
                     f"acc rules {sc.get('accuracy_rules', 0):.3f} ~ jev "
                     f"{sc.get('accuracy_jev_majority', 0):.3f} (Jev KHONG "
                     "hay hon rules -> cuong co 'rules quyet, LLM doc')",
                     f"n={sc.get('n_queries', '?')} x {sc.get('runs', '?')}",
                     "python -m scripts.self_consistency_p7 --n 60 --runs 3",
                     ""))

    # ---- P7c (stress_llm_p7.json) - doi cham, CHUA co so
    st = _load("stress_llm_p7.json")
    if st:
        rows.append(("P7c stress LLM",
                     f"{len(st)} mau Ollama (qwen2.5:3b) - "
                     "kappa CHA CO (doi user cham gold)",
                     "moi au sinh LLM moho; doi: review 6 mau kho "
                     "(SLP7-003/010/016/019/024/026) trong "
                     "stress_llm_p7_gold_DRAFT.csv -> cham -> chay lenh ben duoi",
                     str(len(st)),
                     "python -m scripts.stress_llm_p7 --gold-csv "
                     "data/dataset_2000/stress_llm_p7_gold.csv",
                     "KHONG bieu dien so P7c truoc khi cham gold"))

    # ---- E5 (jev_multi_p8.json)
    e5 = _load("jev_multi_p8.json")
    if e5:
        res = e5.get("results", {})
        ab = res.get("AB", {}).get("multi_only", {})
        a = res.get("A", {}).get("multi_only", {})
        b = res.get("B", {}).get("multi_only", {})
        p3 = res.get("p3", {}).get("multi_only", {})
        n = e5.get("n", "?")
        n_multi = res.get("AB", {}).get("multi_only") and \
            next((len(v) for v in [a, b, p3] if v), "?")
        # so mau multi thuc (tu per_item)
        per = e5.get("per_item", {})
        n_multi = sum(1 for d in per.values() if len(d.get("expected", [])) > 1)
        rows.append(("E5 Jev multi (AB)",
                     "multi-only F1 / exact / recall (AB union)",
                     f"{ab.get('f1', 0):.3f} / {ab.get('exact', 0):.3f} / "
                     f"{ab.get('recall', 0):.3f}",
                     f"pilot n={n} ({n_multi} multi-only)",
                     "python -m scripts.eval_jev_multi_p8 --n 95",
                     "P3 baseline multi-only F1 "
                     f"{p3.get('f1', 0):.3f}; A={a.get('f1', 0):.3f}, "
                     f"B={b.get('f1', 0):.3f}; requests E5: "
                     f"{res.get('A', {}).get('total_requests', '?')}+{res.get('AB', {}).get('total_requests', '?')} (AB=2 req/mau)"))

    # ---- E5c (jev_multi_sc_p8.json) - LOI, ghi ro
    e5c = _load("jev_multi_sc_p8.json")
    if e5c:
        mo = e5c.get("results", {}).get("E5c", {}).get("multi_only", {})
        rows.append(("E5c self-consistency (LOI)",
                     "A x3 majority - F1 by A (KHONG loai vao bang chu)",
                     f"{mo.get('f1', 0):.3f} (by A don lan, ton 3x request)",
                     "95 x3",
                     "python -m scripts.eval_jev_multi_sc_p8 --n 95 --runs 3",
                     "19 loi cua A la BIAS he thong (noul y dung "
                     "0.05-0.27, spread 0.028/3 luot): model that he thong, "
                     "khong phai noise -> self-consistency khong loai duoc. "
                     "Luon van: 'self-consistency chi loai nhieu ngau "
                     "nhiencan thay do, khong thien he thong'"))

    # ---- Gmail (trang thai, khong so)
    rows.append(("Gmail (BAT BUOC)",
                 "adapter + MailProcessor da co - chua chay OAUTH",
                 "can user tao GCP project + OAuth Client -> token vao "
                 ".env -> toi vit flow (hiện GmailAdapter chi nhan "
                 "access_token san)",
                 "-",
                 "GmailAdapter -> MailProcessor -> engine -> SMTP (da ket no)",
                 "GCP (KHONG Supabase); SQLite giu toan bo trang thai"))

    return {"rows": rows,
            "note": ("P9 master table: moi dong = so + n + lenh tai lap + ghi "
                     "chan. E5c va P7c CHUA du kien bieu dien ket qua nhanh - "
                     "ghi ro ly do (bat bien so phai truy ve duoc ve code).")}


def main() -> int:
    t = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(t, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[P9] {len(t['rows'])} dong -> {OUT.name}\n")
    for r in t["rows"]:
        print(f"  {r[0][:16]:16} | {r[1][:28]:28} | {str(r[2])[:44]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
