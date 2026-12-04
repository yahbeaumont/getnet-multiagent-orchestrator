"""Offline evaluation harness for the agent orchestration.

Usage:
    python -m eval.run_eval                 # uses LLM_PROVIDER from the environment
    python -m eval.run_eval --json out.json # also writes the full report

Each dataset row declares the expected routing (which agents must run), whether a human
handoff is expected, required keywords and forbidden phrases. The runner reports pass rate,
routing accuracy, handoff accuracy, keyword recall, p50/p95 latency and token usage, and
exits with code 1 when the pass rate falls below `--threshold`.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

from app.bootstrap import build_orchestrator
from app.core.config import get_settings

DATASET = Path(__file__).resolve().parent / "dataset.jsonl"


def load_dataset() -> list[dict]:
    return [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]


def score_row(row: dict, result) -> dict:
    answer = result.answer.lower()
    missing_agents = [agent for agent in row["expect_agents"] if agent not in result.agent_path]
    keywords = [word for word in row["must_include_any"] if word.lower() in answer]
    forbidden = [word for word in row["must_not_include"] if word.lower() in answer]
    handoff_ok = (result.handoff is not None) == row["expect_handoff"]
    passed = not missing_agents and bool(keywords) and not forbidden and handoff_ok
    return {
        "id": row["id"],
        "passed": passed,
        "agent_path": result.agent_path,
        "missing_agents": missing_agents,
        "handoff_ok": handoff_ok,
        "keyword_hits": keywords,
        "forbidden_hits": forbidden,
        "confidence": result.confidence,
        "latency_ms": result.latency_ms,
        "tokens": result.usage["prompt_tokens"] + result.usage["completion_tokens"],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", type=Path, default=Path(__file__).resolve().parent / "report.json")
    parser.add_argument("--threshold", type=float, default=0.8)
    args = parser.parse_args()

    settings = get_settings()
    orchestrator, _ = build_orchestrator(settings)
    rows = load_dataset()
    scores = [score_row(row, orchestrator.handle(message=row["message"], user_id=row["user_id"])) for row in rows]

    latencies = [score["latency_ms"] for score in scores]
    passed = sum(score["passed"] for score in scores)
    report = {
        "mode": orchestrator.llm_mode,
        "model": settings.llm_model if orchestrator.llm_mode == "llm" else "extractive",
        "total": len(scores),
        "passed": passed,
        "pass_rate": round(passed / len(scores), 3),
        "routing_accuracy": round(sum(not s["missing_agents"] for s in scores) / len(scores), 3),
        "handoff_accuracy": round(sum(s["handoff_ok"] for s in scores) / len(scores), 3),
        "p50_latency_ms": int(statistics.median(latencies)),
        "p95_latency_ms": sorted(latencies)[max(0, int(len(latencies) * 0.95) - 1)],
        "total_tokens": sum(s["tokens"] for s in scores),
        "failures": [s for s in scores if not s["passed"]],
        "scores": scores,
    }
    args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"mode={report['mode']} model={report['model']} rows={report['total']}")
    print(
        f"pass_rate={report['pass_rate']:.0%} routing={report['routing_accuracy']:.0%} "
        f"handoff={report['handoff_accuracy']:.0%} p50={report['p50_latency_ms']}ms "
        f"p95={report['p95_latency_ms']}ms tokens={report['total_tokens']}"
    )
    for failure in report["failures"]:
        print(
            f"  FAIL {failure['id']}: agents={failure['agent_path']} missing={failure['missing_agents']} "
            f"keywords={failure['keyword_hits']} forbidden={failure['forbidden_hits']} "
            f"handoff_ok={failure['handoff_ok']}"
        )
    return 0 if report["pass_rate"] >= args.threshold else 1


if __name__ == "__main__":
    sys.exit(main())
