"""CLI reliability & API verification runner for HireFlow AI."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.evaluator import run_reliability_suite  # noqa: E402


async def main() -> int:
    report = await run_reliability_suite()
    print(f"\nHireFlow AI Reliability Suite: {report['passed']}/{report['total']} passed ({report['pass_rate']}%)\n")
    for item in report["results"]:
        status = "PASS" if item["passed"] else "FAIL"
        print(f"[{status}] ({item['category']}) {item['name']}\n       -> {item['detail']}")
    print()
    return 0 if report["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
