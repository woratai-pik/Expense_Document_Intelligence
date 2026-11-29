"""ใช้กฎชุดปัจจุบันตัดสินผลการอ่านที่บันทึกไว้แล้วของ run เดิมใหม่ (ไม่เรียกโมเดลซ้ำ) ผลลัพธ์ไปที่ <run>_rules-current

    python eval/rescore_rules.py test_main_ollama-qwen3.5-4b_v2

ค่าที่อ่านได้ สถานะฟิลด์ ความมั่นใจ และหมวดของ AI ไม่เปลี่ยน คำนวณใหม่เฉพาะผลกฎ (R5 ใช้ผลตรวจซ้ำเดิมของ run)
ใช้เมื่อแก้กฎ เพื่อรายงานผลของกฎชุดล่าสุดบนคำตอบเดิมของ Vision LLM ได้โดยไม่ต้องรันโมเดลใหม่"""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "eval"))
from edi.categorize import keyword_category  # noqa: E402
from edi.rules import Company, RuleResult, overall_status, run_rules  # noqa: E402
from run_eval import charts, compute_metrics, report  # noqa: E402

run = sys.argv[1]
src, dst = ROOT / "eval/results" / run, ROOT / "eval/results" / (run + "_rules-current")
dst.mkdir(exist_ok=True)
co = Company(**{k: v for k, v in json.loads((ROOT / "dataset/company.json").read_text()).items() if not k.startswith("_")})
labels = [json.loads(l) for l in (ROOT / "dataset/labels.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
preds = [json.loads(l) for l in (src / "predictions.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
out = []
for p in preds:
    if p["stage"] == "done":
        kw = keyword_category(p["values"].get("seller_name"), [], "")
        rules = run_rules(p["values"], p["states"], p["confidence"], co, p["duplicate"], p["category"] or "unknown",
                          p["category_confidence"] or 0.0, kw)
        if p["suspicious"]:
            rules.append(RuleResult("S1", "S1", "REVIEW", "prompt injection flagged", {}))
        p = dict(p, ai_status=overall_status(rules), rules=[{"code": r.code, "status": r.status, "message": r.message} for r in rules])
    out.append(p)
with open(dst / "predictions.jsonl", "w", encoding="utf-8") as f:
    for p in out:
        f.write(json.dumps(p, ensure_ascii=False) + "\n")
m = compute_metrics([r for r in labels if r["document_id"] in {p["document_id"] for p in out}], out)
m["meta"] = json.loads((src / "metrics.json").read_text(encoding="utf-8"))["meta"] | {"run": run + "_rules-current",
                                                                                       "note": "rescored with current rules, reader output unchanged"}
(dst / "metrics.json").write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
charts(m, dst)
(dst / "report.md").write_text(report(m), encoding="utf-8")
print("→", dst / "report.md")
