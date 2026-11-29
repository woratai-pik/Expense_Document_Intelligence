"""The central Document Processing Pipeline — called by the web API *and* by the evaluation scripts,
so what we measure is exactly what users get.

load → quality gate → prepare image → extract (AI) → duplicate check → categorise → rules
"""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

from . import quality as q
from .categorize import keyword_category
from .duplicates import Fingerprint, compute_phash, find_duplicate
from .extractors import ExtractionError, Extractor, MockExtractor
from .rules import Company, RuleResult, overall_status, run_rules
from .schema import KEY_FIELDS, ExtractorOutput
from .thai import digits_only, parse_printed_date


@dataclass
class PipelineResult:
    stage: str                      # quality_failed | extraction_failed | done
    ai_status: str                  # PASS | REVIEW | FAIL
    quality: dict[str, Any]
    sha256: str
    phash: Optional[str] = None
    prepared_jpeg: Optional[bytes] = None
    output: Optional[ExtractorOutput] = None
    values: dict[str, Any] = field(default_factory=dict)
    states: dict[str, str] = field(default_factory=dict)
    confidence: dict[str, float] = field(default_factory=dict)
    rules: list[RuleResult] = field(default_factory=list)
    duplicate: dict[str, Any] = field(default_factory=dict)
    keyword_category: Optional[str] = None
    error: Optional[str] = None
    timings_ms: dict[str, float] = field(default_factory=dict)


def extraction_values(out: ExtractorOutput) -> tuple[dict[str, Any], dict[str, str], dict[str, float]]:
    ex = out.extraction
    values = {k: getattr(ex, k) for k in KEY_FIELDS}
    printed = parse_printed_date(ex.invoice_date_text)
    if printed:  # deterministic Buddhist-year conversion overrides the model's own arithmetic
        values["invoice_date"] = printed
    for k in ("seller_tax_id", "buyer_tax_id"):
        if values[k]:
            values[k] = digits_only(values[k]) or None
    values["items"] = [i.model_dump() for i in ex.items]
    return values, ex.field_states(), ex.confidences()


def evaluate(values: dict[str, Any], states: dict[str, str], conf: dict[str, float], company: Company,
             sha256: str, phash: Optional[str], existing: Iterable[Fingerprint], ai_cat: str, ai_cat_conf: float,
             receipt_id: Optional[int] = None, raw_text: str = "", suspicious: bool = False
             ) -> tuple[list[RuleResult], dict[str, Any], Optional[str]]:
    """Re-runnable part (also used after a human edits fields)."""
    fp = Fingerprint(receipt_id, sha256, phash, values.get("seller_tax_id"), values.get("invoice_number"),
                     values.get("invoice_date"), values.get("total_amount"))
    dup = find_duplicate(fp, existing)
    kw = keyword_category(values.get("seller_name"), [i.get("description", "") for i in values.get("items") or []],
                          raw_text)
    results = run_rules(values, states, conf, company, dup, ai_cat, ai_cat_conf, kw)
    if suspicious:
        results.append(RuleResult("S1", "S1 ความปลอดภัย (Prompt Injection)", "REVIEW",
                                  "พบข้อความในเอกสารที่พยายามสั่งระบบ — ระบบไม่ทำตาม และส่งให้คนตรวจ", {}))
    else:
        results.append(RuleResult("S1", "S1 ความปลอดภัย (Prompt Injection)", "PASS", "ไม่พบข้อความที่พยายามสั่งระบบ", {}))
    return results, dup, kw


def process_document(path: str | Path, company: Company, existing: Iterable[Fingerprint],
                     extractor: Extractor, receipt_id: Optional[int] = None) -> PipelineResult:
    t_start = time.perf_counter()
    timings: dict[str, float] = {}
    raw = Path(path).read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    try:
        rgb, is_digital = q.load_document(path)
    except Exception:  # corrupt / unsupported file
        rep = q.QualityReport(passed=False, is_digital=False)
        rep.add("unreadable_file")
        return PipelineResult("quality_failed", "FAIL", rep.to_dict(), sha)
    timings["load"] = (time.perf_counter() - t_start) * 1000

    t = time.perf_counter()
    report = q.assess(rgb, is_digital)
    phash = compute_phash(rgb)
    timings["quality"] = (time.perf_counter() - t) * 1000
    if not report.passed:  # gate: do not pay for an AI call on an unreadable photo
        timings["total"] = (time.perf_counter() - t_start) * 1000
        return PipelineResult("quality_failed", "FAIL", report.to_dict(), sha, phash, timings_ms=timings)

    t = time.perf_counter()
    jpeg = q.prepare_for_ai(rgb, report.metrics.get("skew_deg", 0.0))
    timings["prepare"] = (time.perf_counter() - t) * 1000

    if isinstance(extractor, MockExtractor):
        extractor.current_file_sha = sha
    t = time.perf_counter()
    try:
        out = extractor.extract(jpeg)
    except ExtractionError as e:
        timings["ai"] = (time.perf_counter() - t) * 1000
        timings["total"] = (time.perf_counter() - t_start) * 1000
        return PipelineResult("extraction_failed", "REVIEW", report.to_dict(), sha, phash, jpeg,
                              error=str(e), timings_ms=timings)
    timings["ai"] = (time.perf_counter() - t) * 1000

    ex = out.extraction
    if ex.image_report:  # the vision model's own view on crop/glare complements the pixel heuristics
        codes = {i["code"] for i in report.issues}
        if not ex.image_report.document_fully_visible and "cropped" not in codes:
            report.add("cropped")
            report.issues[-1]["source"] = "ai"
        if ex.image_report.glare_obscures_text and "glare" not in codes:
            report.add("glare")
            report.issues[-1]["source"] = "ai"

    values, states, conf = extraction_values(out)
    t = time.perf_counter()
    rules, dup, kw = evaluate(values, states, conf, company, sha, phash, existing, ex.category,
                              ex.category_confidence, receipt_id, ex.raw_text, ex.suspicious_instructions)
    timings["rules"] = (time.perf_counter() - t) * 1000
    timings["total"] = (time.perf_counter() - t_start) * 1000
    return PipelineResult("done", overall_status(rules), report.to_dict(), sha, phash, jpeg, out,
                          values, states, conf, rules, dup, kw, timings_ms=timings)
