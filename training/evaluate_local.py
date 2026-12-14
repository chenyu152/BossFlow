"""Offline benchmark evaluator for comparing local GGUF (Ollama / llama-server) vs cloud LLMs.

Measures:
- First-pass JSON parse success rate (target >= 99.5%)
- Zero-hallucination grounding pass rate (target >= 99.0%)
- Atomicity & any_of compliance score
- Dynamic catalog reuse score
- Mean latency per request (ms)

Usage:
  python -m training.evaluate_local --api-base http://127.0.0.1:11434/v1 --model bossflow-local --api-key ollama
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import requests

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from training.rewards import parse_task_output, score_completion


def evaluate_endpoint(
    holdout_file: Path,
    *,
    api_base: str,
    model: str,
    api_key: str,
    limit: int = 200,
) -> dict[str, Any]:
    rows = [
        json.loads(line)
        for line in holdout_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ][:limit]
    if not rows:
        raise ValueError(f"Holdout dataset is empty: {holdout_file}")

    parse_ok = 0
    zero_hallucination = 0
    totals: list[float] = []
    atoms: list[float] = []
    catalogs: list[float] = []
    roles: list[float] = []
    latencies_ms: list[float] = []
    by_task: dict[str, dict[str, Any]] = {}

    for idx, row in enumerate(rows, start=1):
        meta = json.loads(row["meta_json"]) if isinstance(row.get("meta_json"), str) else row["meta"]
        task = str(meta.get("task") or row.get("task") or "jd_extract")
        t0 = time.perf_counter()
        resp = requests.post(
            f"{api_base.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"model": model, "messages": row["prompt"], "temperature": 0.05, "max_tokens": 4500},
            timeout=120,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        latencies_ms.append(elapsed_ms)
        resp.raise_for_status()
        content = str(resp.json()["choices"][0]["message"]["content"])

        parsed = parse_task_output(task, content) is not None
        if parsed:
            parse_ok += 1
        sc = score_completion(content, meta)
        no_halluc = sc["grounding"] > 0
        if no_halluc:
            zero_hallucination += 1
        totals.append(sc["total"])
        atoms.append(sc["atomicity"])
        catalogs.append(sc["catalog"])
        roles.append(sc["role"])

        tb = by_task.setdefault(task, {"count": 0, "parse_ok": 0, "zero_halluc": 0, "total_sum": 0.0, "ms_sum": 0.0})
        tb["count"] += 1
        tb["parse_ok"] += int(parsed)
        tb["zero_halluc"] += int(no_halluc)
        tb["total_sum"] += sc["total"]
        tb["ms_sum"] += elapsed_ms

        if idx % 10 == 0 or idx == len(rows):
            print(f"[{idx}/{len(rows)}] parse={parse_ok/idx:.1%} | zero_halluc={zero_hallucination/idx:.1%} | avg_ms={sum(latencies_ms)/idx:.0f}")

    n = len(rows)
    by_task_summary = {
        t: {
            "samples": b["count"],
            "firstPassJsonRate": round(b["parse_ok"] / b["count"], 4),
            "zeroHallucinationRate": round(b["zero_halluc"] / b["count"], 4),
            "meanTotalReward": round(b["total_sum"] / b["count"], 4),
            "meanLatencyMs": round(b["ms_sum"] / b["count"], 1),
        }
        for t, b in sorted(by_task.items())
    }
    return {
        "model": model,
        "samples": n,
        "firstPassJsonRate": round(parse_ok / n, 4),
        "zeroHallucinationRate": round(zero_hallucination / n, 4),
        "meanAtomicity": round(sum(atoms) / n, 4),
        "meanCatalogReuse": round(sum(catalogs) / n, 4),
        "meanRoleConsistency": round(sum(roles) / n, 4),
        "meanTotalReward": round(sum(totals) / n, 4),
        "meanLatencyMs": round(sum(latencies_ms) / n, 1),
        "byTask": by_task_summary,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate local or cloud LLM on BossFlow holdout benchmark")
    parser.add_argument("--holdout", default="training/datasets/eval_holdout.jsonl")
    parser.add_argument("--api-base", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--api-key", default="ollama")
    parser.add_argument("--limit", type=int, default=200)
    args = parser.parse_args()

    summary = evaluate_endpoint(
        Path(args.holdout),
        api_base=args.api_base,
        model=args.model,
        api_key=args.api_key,
        limit=args.limit,
    )
    print("\n=== BossFlow Holdout Benchmark Summary ===")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
