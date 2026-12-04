from __future__ import annotations

import html
import json
from pathlib import Path

from .models import CaseResult


def write_report(results: list[CaseResult], output: Path) -> None:
    summary = {"total": len(results), "passed": sum(x.status == "passed" for x in results), "failed": sum(x.status == "failed" for x in results), "errors": sum(x.status == "error" for x in results), "results": [x.as_dict() for x in results]}
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    rows = "".join(f"<tr><td>{html.escape(x.device_id)}</td><td>{html.escape(x.case_id)}</td><td>{html.escape(x.status)}</td><td>{html.escape(x.message)}</td></tr>" for x in results)
    page = f"<!doctype html><meta charset=utf-8><title>Store farm report</title><h1>Store farm report</h1><p>Total {summary['total']} · passed {summary['passed']} · failed {summary['failed']} · errors {summary['errors']}</p><table border=1 cellpadding=6><tr><th>Device</th><th>Case</th><th>Status</th><th>Detail</th></tr>{rows}</table>"
    (output / "report.html").write_text(page, encoding="utf-8")
