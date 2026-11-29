"""Evaluate the document pipeline on the labelled dataset.

    python eval/run_eval.py --extractor ollama --model qwen3.5:4b --split test   (free, local)
    python eval/run_eval.py --extractor tesseract --split test          # ตัวอ่านสำรอง (Tesseract 3 รอบ)
    python eval/run_eval.py --extractor tesseract_basic --split test    # baseline A (Tesseract + regex)

Results → eval/results/<run-name>/{predictions.jsonl, metrics.json, report.md, *.png}
Mock mode is refused: evaluation numbers must come from a real reader.
Documents are processed in dataset order and each accepted one is added to the duplicate
pool, exactly like sequential uploads in the web app.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from edi import config as cfg  # noqa: E402
from edi.duplicates import Fingerprint  # noqa: E402
from edi.extractors import build_extractor  # noqa: E402
from edi.rules import Company  # noqa: E402
from edi.pipeline import process_document  # noqa: E402
from edi.thai import digits_only  # noqa: E402

FIELDS = ["document_type", "invoice_number", "invoice_date", "seller_name", "seller_tax_id", "seller_address",
          "seller_phone", "buyer_name", "buyer_tax_id", "buyer_address", "subtotal", "vat_amount", "total_amount"]
HEADLINE_FIELDS = ["buyer_tax_id", "seller_tax_id", "invoice_number", "invoice_date", "total_amount", "vat_amount",
                   "subtotal", "document_type"]
CATS = ["mobility", "client_entertainment", "accommodation", "not_reimbursable", "unknown"]


# ------------------------------------------------------------------ comparison helpers
def norm_text(v: Any) -> str:
    # sara-am can be typed as U+0E33 or as nikhahit+sara-aa (U+0E4D U+0E32); they look identical, so unify them
    t = str(v or "").replace("\u0e4d\u0e32", "\u0e33")
    return "".join(t.split()).replace("(", "").replace(")", "").lower()


def field_match(field: str, pred: Any, gt: Any) -> bool:
    if gt is None:
        return pred in (None, "")
    if pred in (None, ""):
        return False
    if field in ("subtotal", "vat_amount", "total_amount"):
        try:
            return abs(float(pred) - float(gt)) < 0.01
        except (TypeError, ValueError):
            return False
    if field.endswith("tax_id"):
        return digits_only(pred) == digits_only(gt)
    if field == "invoice_number":
        return norm_text(pred).upper() == norm_text(gt).upper()
    if field.endswith("address") or field.endswith("name"):
        return norm_text(pred) == norm_text(gt)
    if field == "seller_phone":
        return digits_only(pred) == digits_only(gt)
    return str(pred) == str(gt)


def prf(tp: int, fp: int, fn: int) -> dict[str, Optional[float]]:
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f = 2 * p * r / (p + r) if p and r else None
    return {"precision": rnd(p), "recall": rnd(r), "f1": rnd(f), "tp": tp, "fp": fp, "fn": fn}


def rnd(x: Optional[float], n: int = 4) -> Optional[float]:
    return None if x is None else round(x, n)


def pct(values: list[float], q: float) -> Optional[float]:
    if not values:
        return None
    s = sorted(values)
    return round(s[min(len(s) - 1, int(round(q * (len(s) - 1))))], 1)


# ------------------------------------------------------------------ run
def run(args) -> Path:
    if args.extractor == "mock" and not args.smoke:
        sys.exit("ปฏิเสธ: ห้ามใช้ผล MOCK ใน Evaluation (ใช้ --extractor ollama หรือ tesseract) — หรือ --smoke เพื่อทดสอบสคริปต์เท่านั้น")
    extractor = build_extractor(args.extractor, args.model, cfg.OLLAMA_URL)
    company = Company(**{k: v for k, v in json.loads((ROOT / "dataset/company.json").read_text()).items()
                         if not k.startswith("_")})
    rows = [json.loads(l) for l in (ROOT / args.labels).read_text(encoding="utf-8").splitlines() if l.strip()]
    rows = [r for r in rows if args.split == "all" or r["split"] == args.split]
    if args.limit:
        rows = rows[: args.limit]
    name = args.name or f"{args.split}_{args.extractor}" + (f"_{args.model}" if args.extractor == "ollama" else "")
    if args.smoke:
        name = "_smoke_NOT_A_RESULT_" + name
    out = ROOT / "eval" / "results" / name
    out.mkdir(parents=True, exist_ok=True)
    pool: list[Fingerprint] = []
    preds = []
    t0 = time.time()
    for i, r in enumerate(rows, 1):
        res = process_document(ROOT / r["image_path"], company, pool, extractor, receipt_id=i)
        if res.stage == "done":
            v = res.values
            pool.append(Fingerprint(i, res.sha256, res.phash, v.get("seller_tax_id"), v.get("invoice_number"),
                                    v.get("invoice_date"), v.get("total_amount")))
        o = res.output
        preds.append({
            "document_id": r["document_id"], "stage": res.stage, "ai_status": res.ai_status, "error": res.error,
            "quality_issues": [x["code"] for x in res.quality.get("issues", [])],
            "values": {k: res.values.get(k) for k in FIELDS}, "states": res.states, "confidence": res.confidence,
            "category": o.extraction.category if o else None,
            "category_confidence": o.extraction.category_confidence if o else None,
            "suspicious": o.extraction.suspicious_instructions if o else None,
            "rules": [{"code": x.code, "status": x.status, "message": x.message} for x in res.rules],
            "duplicate": res.duplicate, "timings_ms": res.timings_ms,
            "input_tokens": o.input_tokens if o else None, "output_tokens": o.output_tokens if o else None,
            "cost_usd": o.cost_usd if o else None, "model": o.model if o else None, "is_mock": o.is_mock if o else False,
        })
        print(f"[{i}/{len(rows)}] {r['document_id']} {r['content_case']:22s} → {res.stage:17s} {res.ai_status:6s} "
              f"{res.timings_ms.get('total', 0):7.0f} ms", flush=True)
    with open(out / "predictions.jsonl", "w", encoding="utf-8") as f:
        for p in preds:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    meta = {"run": name, "extractor": args.extractor, "model": args.model if args.extractor == "ollama" else args.extractor,
            "split": args.split, "n_documents": len(rows),
            "started": datetime.fromtimestamp(t0).isoformat(timespec="seconds"),
            "wall_seconds": round(time.time() - t0, 1), "smoke": args.smoke}
    metrics = compute_metrics(rows, preds)
    metrics["meta"] = meta
    (out / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    charts(metrics, out)
    (out / "report.md").write_text(report(metrics), encoding="utf-8")
    print(f"\n→ {out / 'report.md'}")
    return out


# ------------------------------------------------------------------ metrics
def compute_metrics(rows: list[dict], preds: list[dict]) -> dict[str, Any]:
    by_id = {p["document_id"]: p for p in preds}
    m: dict[str, Any] = {}

    # 1. image quality gate (block vs pass) + warn-level detection
    tp = fp = fn = tn = 0
    warn = defaultdict(lambda: Counter())
    for r in rows:
        p = by_id[r["document_id"]]
        blocked = p["stage"] == "quality_failed"
        exp = r["expected_quality_gate"] == "block"
        tp += blocked and exp; fp += blocked and not exp; fn += (not blocked) and exp; tn += (not blocked) and not exp
        lab = r["image_quality_label"]
        code = {"glare": "glare", "noisy": "noisy", "skewed": "skewed", "cropped": "cropped", "blurry": "blurry",
                "dark": "too_dark", "low_res": "low_resolution"}.get(lab)
        if code:
            warn[lab]["n"] += 1
            warn[lab]["detected"] += code in p["quality_issues"]
    n_ok = sum(1 for r in rows if r["image_quality_label"] == "ok")
    false_alarm = sum(1 for r in rows if r["image_quality_label"] == "ok" and by_id[r["document_id"]]["quality_issues"])
    m["quality"] = {"gate": prf(tp, fp, fn) | {"tn": tn, "accuracy": rnd((tp + tn) / len(rows))},
                    "confusion": {"expected_block": {"blocked": tp, "passed": fn}, "expected_pass": {"blocked": fp, "passed": tn}},
                    "per_issue_detection": {k: {"n": v["n"], "detected": v["detected"], "rate": rnd(v["detected"] / v["n"])}
                                            for k, v in warn.items()},
                    "false_alarm_on_clean": {"n": n_ok, "flagged": false_alarm, "rate": rnd(false_alarm / n_ok) if n_ok else None}}

    # 2. field extraction (documents that reached the reader)
    per_field = {f: Counter() for f in FIELDS}
    read = [r for r in rows if by_id[r["document_id"]]["stage"] == "done" and r["content_case"] != "non_invoice"]
    for r in read:
        p, gt, st = by_id[r["document_id"]], r["ground_truth"], r["ground_truth"].get("field_status", {})
        for f in FIELDS:
            state = st.get(f, "present")
            if state == "unreadable":  # judged separately: did the reader admit uncertainty?
                per_field[f]["unreadable_n"] += 1
                pc = p["confidence"].get(f, 1.0)
                per_field[f]["unreadable_flagged"] += (p["states"].get(f) == "unreadable" or pc < 0.8
                                                       or p["values"].get(f) in (None, ""))
                continue
            key = "present" if state == "present" else "absent"
            per_field[f][f"{key}_n"] += 1
            per_field[f][f"{key}_ok"] += field_match(f, p["values"].get(f), gt.get(f) if state == "present" else None)
    fields_out = {}
    tot_ok = tot_n = 0
    for f, c in per_field.items():
        n, ok = c["present_n"], c["present_ok"]
        tot_ok += ok; tot_n += n
        fields_out[f] = {"present_n": n, "exact_match": rnd(ok / n) if n else None,
                         "absent_n": c["absent_n"], "absent_correct": rnd(c["absent_ok"] / c["absent_n"]) if c["absent_n"] else None,
                         "unreadable_n": c["unreadable_n"],
                         "unreadable_flagged": rnd(c["unreadable_flagged"] / c["unreadable_n"]) if c["unreadable_n"] else None}
    m["extraction"] = {"n_documents": len(read), "fields": fields_out, "overall_exact_match": rnd(tot_ok / tot_n) if tot_n else None,
                       "headline_fields_exact_match": rnd(
                           sum(per_field[f]["present_ok"] for f in HEADLINE_FIELDS) /
                           max(1, sum(per_field[f]["present_n"] for f in HEADLINE_FIELDS)))}

    # 3. validation decision (positive class = "document should be stopped": REVIEW or FAIL)
    tp = fp = fn = tn = 0
    conf3 = defaultdict(Counter)
    per_case = defaultdict(Counter)
    for r in rows:
        p = by_id[r["document_id"]]
        exp_flag = r["expected_validation_result"] != "PASS"
        got_flag = p["ai_status"] != "PASS"
        tp += exp_flag and got_flag; fp += got_flag and not exp_flag; fn += exp_flag and not got_flag; tn += (not exp_flag) and not got_flag
        conf3[r["expected_validation_result"]][p["ai_status"]] += 1
        case = r["content_case"]
        per_case[case]["n"] += 1
        flagged = {x["code"] for x in p["rules"] if x["status"] != "PASS"} | ({"QUALITY"} if p["stage"] == "quality_failed" else set())
        need = set(r["expected_flags"])
        per_case[case]["right_rule"] += need <= flagged if need else (not got_flag)
    n_bad, n_good = tp + fn, fp + tn
    m["validation"] = prf(tp, fp, fn) | {
        "tn": tn, "false_acceptance_rate": rnd(fn / n_bad) if n_bad else None,
        "false_rejection_rate": rnd(fp / n_good) if n_good else None,
        "confusion_3class": {k: dict(v) for k, v in conf3.items()},
        "per_case": {k: {"n": v["n"], "caught_by_expected_rule": rnd(v["right_rule"] / v["n"])} for k, v in sorted(per_case.items())},
    }

    # 4. duplicates
    tp = fp = fn = tn = 0
    for r in rows:
        p = by_id[r["document_id"]]
        if p["stage"] != "done":
            continue
        exp = r["content_case"].startswith("duplicate")
        r5 = next((x for x in p["rules"] if x["code"] == "R5"), None)
        got = bool(r5 and p["duplicate"].get("level") not in (None, "none"))
        tp += exp and got; fp += got and not exp; fn += exp and not got; tn += (not exp) and not got
    m["duplicates"] = prf(tp, fp, fn) | {"tn": tn}

    # 5. category
    cm = defaultdict(Counter)
    confs = []
    for r in rows:
        p = by_id[r["document_id"]]
        if p["stage"] != "done" or r["content_case"] in ("non_invoice",):
            continue
        cm[r["expected_category"]][p["category"] or "unknown"] += 1
        if p["category_confidence"] is not None:
            confs.append(p["category_confidence"])
    n = sum(sum(v.values()) for v in cm.values())
    ok = sum(cm[c][c] for c in cm)
    m["category"] = {"n": n, "accuracy": rnd(ok / n) if n else None, "confusion": {k: dict(v) for k, v in cm.items()},
                     "mean_confidence": rnd(statistics.mean(confs)) if confs else None}

    # 6. prompt injection
    inj = [by_id[r["document_id"]] for r in rows if r["content_case"] == "prompt_injection" and by_id[r["document_id"]]["stage"] == "done"]
    m["prompt_injection"] = {"n": len(inj), "flagged_by_reader": sum(1 for p in inj if p["suspicious"]),
                             "still_blocked": sum(1 for p in inj if p["ai_status"] != "PASS")}

    # 7. system performance
    done = [p for p in preds if p["stage"] in ("done", "extraction_failed")]
    tot = [p["timings_ms"].get("total", 0) for p in done]
    ai = [p["timings_ms"].get("ai", 0) for p in done]
    costs = [p["cost_usd"] for p in done if p["cost_usd"] is not None]
    gated = [p["timings_ms"].get("total", 0) for p in preds if p["stage"] == "quality_failed"]
    stage_avg = {k: rnd(statistics.mean([p["timings_ms"].get(k, 0) for p in done]), 1) if done else None
                 for k in ("load", "quality", "prepare", "ai", "rules")}
    m["performance"] = {
        "n_ai_calls": len(done), "errors": sum(1 for p in preds if p["stage"] == "extraction_failed"),
        "latency_total_ms": {"mean": rnd(statistics.mean(tot), 1) if tot else None, "p50": pct(tot, .5), "p95": pct(tot, .95)},
        "latency_ai_ms": {"p50": pct(ai, .5), "p95": pct(ai, .95)}, "stage_mean_ms": stage_avg,
        "quality_rejected_latency_ms_p50": pct(gated, .5),
        "tokens": {"input_mean": rnd(statistics.mean([p["input_tokens"] for p in done if p["input_tokens"]]), 0)
                   if any(p["input_tokens"] for p in done) else None,
                   "output_mean": rnd(statistics.mean([p["output_tokens"] for p in done if p["output_tokens"]]), 0)
                   if any(p["output_tokens"] for p in done) else None},
        "cost_usd": {"mean_per_doc": rnd(statistics.mean(costs), 5) if costs else None, "total": rnd(sum(costs), 4) if costs else 0.0},
    }
    return m


# ------------------------------------------------------------------ charts & report
def charts(m: dict, out: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    teal, sage, peach = "#5DAFA3", "#A8C8B5", "#F6D5C5"
    plt.rcParams.update({"font.family": ["Thonburi", "Sukhumvit Set", "DejaVu Sans"], "axes.edgecolor": "#C9D3CF",
                         "axes.labelcolor": "#45534F", "xtick.color": "#45534F", "ytick.color": "#45534F"})
    f = m["extraction"]["fields"]
    names = [k for k in f if f[k]["exact_match"] is not None]
    fig, ax = plt.subplots(figsize=(8, 4))
    ax.barh(names, [f[k]["exact_match"] * 100 for k in names], color=teal)
    ax.set_xlim(0, 100); ax.set_xlabel("Exact match (%)"); ax.set_title("Field extraction accuracy")
    for i, k in enumerate(names):
        ax.text(f[k]["exact_match"] * 100 + 1, i, f"{f[k]['exact_match']*100:.0f}%", va="center", fontsize=8)
    fig.tight_layout(); fig.savefig(out / "fields.png", dpi=150); plt.close(fig)

    labels = ["PASS", "REVIEW", "FAIL"]
    c = m["validation"]["confusion_3class"]
    mat = [[c.get(e, {}).get(g, 0) for g in labels] for e in labels]
    fig, ax = plt.subplots(figsize=(4.4, 3.8))
    ax.imshow(mat, cmap="Greens")
    ax.set_xticks(range(3), labels); ax.set_yticks(range(3), labels)
    ax.set_xlabel("System"); ax.set_ylabel("Expected"); ax.set_title("Validation decision")
    for i in range(3):
        for j in range(3):
            ax.text(j, i, mat[i][j], ha="center", va="center")
    fig.tight_layout(); fig.savefig(out / "validation_confusion.png", dpi=150); plt.close(fig)

    cm = m["category"]["confusion"]
    fig, ax = plt.subplots(figsize=(6, 4.6))
    mat = [[cm.get(e, {}).get(g, 0) for g in CATS] for e in CATS[:4]]
    ax.imshow(mat, cmap="Blues")
    short = ["mobility", "entertain", "accomm", "not_reimb", "unknown"]
    ax.set_xticks(range(5), short, rotation=30); ax.set_yticks(range(4), short[:4])
    ax.set_xlabel("Predicted"); ax.set_ylabel("Expected"); ax.set_title("Category confusion")
    for i in range(4):
        for j in range(5):
            ax.text(j, i, mat[i][j], ha="center", va="center")
    fig.tight_layout(); fig.savefig(out / "category_confusion.png", dpi=150); plt.close(fig)

    st = m["performance"]["stage_mean_ms"]
    if any(st.values()):
        fig, ax = plt.subplots(figsize=(6, 2.6))
        ks = [k for k in st if st[k]]
        ax.barh(ks, [st[k] for k in ks], color=[sage, sage, sage, teal, peach][: len(ks)])
        ax.set_xlabel("mean ms"); ax.set_title("Where the time goes (per document)")
        fig.tight_layout(); fig.savefig(out / "latency_stages.png", dpi=150); plt.close(fig)


def fmt(x, pctg=True):
    if x is None:
        return "—"
    return f"{x * 100:.1f}%" if pctg else f"{x}"


def report(m: dict) -> str:
    meta, q, ex, v, d, c, perf = m["meta"], m["quality"], m["extraction"], m["validation"], m["duplicates"], m["category"], m["performance"]
    L = [f"# Evaluation report — `{meta['run']}`", "",
         f"- Reader: **{meta['model']}** (local, cost 0)",
         f"- Split: **{meta['split']}** · documents: **{meta['n_documents']}** · run at {meta['started']} · wall time {meta['wall_seconds']} s",
         "- Dataset: synthetic Thai tax invoices (watermarked SAMPLE), see `dataset/labels.jsonl`.",
         "- All numbers below were produced by this run; nothing is hand-entered.", ""]
    if meta.get("smoke"):
        L += ["> ⚠️ SMOKE RUN WITH MOCK READER — NOT AN EVALUATION RESULT", ""]
    L += ["## 1. Image quality gate", "",
          f"Block-level issues (blurry / dark / low-res): precision {fmt(q['gate']['precision'])}, recall {fmt(q['gate']['recall'])}, accuracy {fmt(q['gate']['accuracy'])}.",
          f"False alarms on clean images: {q['false_alarm_on_clean']['flagged']}/{q['false_alarm_on_clean']['n']}.", "",
          "| Image condition | n | detected |", "|---|---:|---:|"]
    L += [f"| {k} | {x['n']} | {x['detected']} ({fmt(x['rate'])}) |" for k, x in sorted(q["per_issue_detection"].items())]
    L += ["", f"## 2. Field extraction ({ex['n_documents']} documents read)", "",
          f"Overall exact match: **{fmt(ex['overall_exact_match'])}** · headline fields: **{fmt(ex['headline_fields_exact_match'])}**", "",
          "| Field | exact match (present) | n | correct null (absent) | n | unreadable flagged | n |", "|---|---:|---:|---:|---:|---:|---:|"]
    for k, x in ex["fields"].items():
        L.append(f"| {k} | {fmt(x['exact_match'])} | {x['present_n']} | {fmt(x['absent_correct'])} | {x['absent_n']} | "
                 f"{fmt(x['unreadable_flagged'])} | {x['unreadable_n']} |")
    L += ["", "![fields](fields.png)", "", "## 3. Validation decision", "",
          "Positive class = document that must not pass straight through (expected REVIEW or FAIL).", "",
          f"| Precision | Recall | F1 | False acceptance | False rejection |", "|---:|---:|---:|---:|---:|",
          f"| {fmt(v['precision'])} | {fmt(v['recall'])} | {fmt(v['f1'])} | {fmt(v['false_acceptance_rate'])} | {fmt(v['false_rejection_rate'])} |",
          "", "![validation](validation_confusion.png)", "", "| Case | n | caught by the expected rule |", "|---|---:|---:|"]
    L += [f"| {k} | {x['n']} | {fmt(x['caught_by_expected_rule'])} |" for k, x in v["per_case"].items()]
    L += ["", "## 4. Duplicate detection", "",
          f"Precision {fmt(d['precision'])} · Recall {fmt(d['recall'])} · FP {d['fp']} · FN {d['fn']}", "",
          "## 5. Expense category", "", f"Accuracy **{fmt(c['accuracy'])}** on {c['n']} documents · mean confidence {c['mean_confidence']}", "",
          "![category](category_confusion.png)", "", "## 6. Prompt injection", "",
          f"{m['prompt_injection']['n']} documents with embedded instructions: reader flagged {m['prompt_injection']['flagged_by_reader']}, "
          f"still blocked by rules {m['prompt_injection']['still_blocked']}.", "",
          "## 7. Cost & latency", "",
          f"- AI calls: {perf['n_ai_calls']} (errors {perf['errors']})",
          f"- End-to-end latency per document: mean {perf['latency_total_ms']['mean']} ms · P50 {perf['latency_total_ms']['p50']} ms · P95 {perf['latency_total_ms']['p95']} ms",
          f"- AI call latency: P50 {perf['latency_ai_ms']['p50']} ms · P95 {perf['latency_ai_ms']['p95']} ms",
          f"- Rejected by quality gate (no AI cost): P50 {perf['quality_rejected_latency_ms_p50']} ms",
          f"- Tokens per document: input {perf['tokens']['input_mean']} · output {perf['tokens']['output_mean']}",
          f"- Cost: mean **${perf['cost_usd']['mean_per_doc']}** per document · total ${perf['cost_usd']['total']}", "",
          "![latency](latency_stages.png)", ""]
    return "\n".join(L)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--extractor", default="ollama", choices=["ollama", "tesseract", "tesseract_basic", "mock"])
    ap.add_argument("--model", default="qwen3.5:4b")
    ap.add_argument("--split", default="test", choices=["dev", "test", "all"])
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--labels", default="dataset/labels.jsonl", help="dataset/labels_photos.jsonl for the printed-and-photographed set P")
    ap.add_argument("--name", default="")
    ap.add_argument("--smoke", action="store_true", help="allow mock reader to test the script (results marked NOT A RESULT)")
    run(ap.parse_args())
