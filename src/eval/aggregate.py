"""Combine the logs of one multi-run experiment into the file the metrics page reads.

Every score is reported per run, so the page can show the mean and the spread
across runs instead of a single number.

    python -m src.eval.aggregate results/raw/A.jsonl results/raw/B.jsonl ...
"""

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

from src.eval.prompt import load_entities
from src.eval.report import _label, _when
from src.settings import ROOT

VERSIONS = ["v0", "v1", "v2"]
FORMATS = ["en", "ttl", "json"]
PRESETS = ["easy", "medium", "hard"]
SPLITS = ["real", "anon"]


def split_of(row: dict) -> str:
    """real or anon. Rows from before the split was logged are told apart by the
    question, which names an F001 / U001 / V001 id only in the anonymised split."""
    if row.get("split"):
        return row["split"]
    return "anon" if re.search(r"\b[FUV]\d{3}\b", row.get("question", "")) else "real"


def load_rows(paths: list[Path]) -> list[dict]:
    rows = []
    for path in paths:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _per_run(rows: list[dict], n_runs: int) -> dict:
    """Exact count for each run index, the item count per run, and the mean accuracy."""
    exact = [0] * n_runs
    count = [0] * n_runs
    for row in rows:
        exact[row["run_index"]] += int(row["exact"])
        count[row["run_index"]] += 1
    n = count[0] if count else 0
    accuracies = [e / c for e, c in zip(exact, count) if c]
    return {
        "exact": exact,
        "n": n,
        "mean": sum(accuracies) / len(accuracies) if accuracies else 0.0,
        "min": min(accuracies) if accuracies else 0.0,
        "max": max(accuracies) if accuracies else 0.0,
    }


def _cells(rows: list[dict], n_runs: int, conditions: list[tuple[str, str]], split: str) -> list[dict]:
    """One cell per model and condition that has rows in this split."""
    out = []
    for model in dict.fromkeys(row["model"] for row in rows):
        for version, fmt in conditions:
            chosen = [
                row for row in rows
                if row["model"] == model and row["version"] == version and row["format"] == fmt and row["split"] == split
            ]
            if chosen:
                out.append({"model": model, "version": version, "format": fmt, "split": split, **_per_run(chosen, n_runs)})
    return out


def _model_info(rows: list[dict]) -> list[dict]:
    info = []
    for model in dict.fromkeys(row["model"] for row in rows):
        mine = [row for row in rows if row["model"] == model]
        info.append({
            "name": model,
            "temperature": mine[0].get("temperature"),
            "reasoning_effort": mine[0].get("reasoning_effort"),
            "n_runs": max(row["run_index"] for row in mine) + 1,
            "calls": len(mine),
            "tokens": sum((row.get("input_tokens") or 0) + (row.get("output_tokens") or 0) for row in mine),
            "formats": [f for f in FORMATS if any(row["format"] == f for row in mine)],
            "when": _when(min(row["run_id"] for row in mine)),
        })
    return info


def drop_duplicates(rows: list[dict]) -> tuple[list[dict], list[str]]:
    """Count each question once per difficulty. Two different starting places can lead the
    generator to the same question and answer; the later task id is dropped."""
    first: dict[tuple, str] = {}
    dropped: set[str] = set()
    for row in sorted(rows, key=lambda item: item["task_id"]):
        if row["split"] != "real":
            continue
        key = (row["type"], row["preset"], row["question"], json.dumps(row["gold"], sort_keys=True))
        owner = first.setdefault(key, row["task_id"])
        if owner != row["task_id"]:
            dropped.add(row["task_id"])
    return [row for row in rows if row["task_id"] not in dropped], sorted(dropped)


def aggregate(rows: list[dict], entities: dict) -> dict:
    rows, dropped = drop_duplicates(rows)
    n_runs = max(row["run_index"] for row in rows) + 1
    present = {(row["version"], row["format"]) for row in rows}
    conditions = [(v, f) for f in FORMATS for v in VERSIONS if (v, f) in present]
    splits = [split for split in SPLITS if any(row["split"] == split for row in rows)]
    types = list(dict.fromkeys(row["type"] for row in rows))
    english = [(v, "en") for v in VERSIONS if (v, "en") in present]

    tasks = []
    real_en = [row for row in rows if row["split"] == "real" and row["format"] == "en"]
    by_task: dict[str, list[dict]] = defaultdict(list)
    for row in real_en:
        by_task[row["task_id"]].append(row)
    for task_id in sorted(by_task, key=lambda key: (by_task[key][0]["type"], PRESETS.index(by_task[key][0]["preset"]), key)):
        chosen = by_task[task_id]
        first = chosen[0]
        cells = []
        for model, version in [(m, v) for m in dict.fromkeys(row["model"] for row in rows) for v, _fmt in english]:
            mine = sorted(
                (row for row in chosen if row["version"] == version and row["model"] == model),
                key=lambda row: row["run_index"],
            )
            if not mine:
                continue
            cells.append({
                "model": model,
                "version": version,
                "correct": sum(int(row["exact"]) for row in mine),
                "runs": len(mine),
                "answers": [_label(row["predicted"], entities) for row in mine],
            })
        tasks.append({
            "task_id": task_id,
            "type": first["type"],
            "preset": first["preset"],
            "question": first["question"],
            "gold": _label(first["gold"], entities),
            "cells": cells,
        })

    first = rows[0]
    run_ids = sorted({row["run_id"] for row in rows})
    return {
        "models": _model_info(rows),
        "dropped_duplicates": dropped,
        "model": first["model"],
        "temperature": first["temperature"],
        "n_runs": n_runs,
        "when": _when(run_ids[0]),
        "run_ids": run_ids,
        "n_tasks": len({row["task_id"] for row in rows}),
        "calls": len(rows),
        "tokens": sum((row.get("input_tokens") or 0) + (row.get("output_tokens") or 0) for row in rows),
        "versions": [v for v in VERSIONS if any(row["version"] == v for row in rows)],
        "formats": [f for f in FORMATS if any(row["format"] == f for row in rows)],
        "splits": splits,
        "overall": [cell for split in splits for cell in _cells(rows, n_runs, conditions, split)],
        "by_type": [
            {"type": t, "cells": [c for split in splits for c in _cells([r for r in rows if r["type"] == t], n_runs, conditions, split)]}
            for t in types
        ],
        "by_preset": [
            {"preset": p, "cells": [c for split in splits for c in _cells([r for r in rows if r["preset"] == p], n_runs, conditions, split)]}
            for p in PRESETS
            if any(row["preset"] == p for row in rows)
        ],
        "tasks": tasks,
    }


def rescore(rows: list[dict], entities: dict) -> int:
    """Score every row again from its stored response with the current scorer. Returns rows changed."""
    from src.eval.score import score_task

    tasks: dict[tuple[str, str], dict] = {}
    changed = 0
    for row in rows:
        key = (row["split"], row["task_id"])
        if key not in tasks:
            tasks[key] = json.loads((ROOT / "tasks" / key[0] / f"{key[1]}.json").read_text(encoding="utf-8"))
        scored = score_task(tasks[key], row["response"], entities)
        changed += int(scored["exact"] != row["exact"])
        row.update(scored)
    return changed


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("logs", nargs="+", type=Path)
    parser.add_argument("--out", type=Path, default=ROOT / "explore" / "data" / "results.json")
    parser.add_argument("--rescore", action="store_true", help="Score stored responses again with the current scorer.")
    args = parser.parse_args()
    rows = load_rows(args.logs)
    for row in rows:
        row["split"] = split_of(row)
    entities = load_entities()
    if args.rescore:
        print(f"re-scored: {rescore(rows, entities)} rows changed")
    result = aggregate(rows, entities)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{args.out}: {result['calls']} calls, {result['n_runs']} runs, splits {result['splits']}")


if __name__ == "__main__":
    main()
