#!/usr/bin/env python3
"""Export validated PACT V2 training_traces from PostgreSQL into JSONL for Ollama QLoRA fine-tuning."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.database import SessionLocal  # noqa: E402
from app.models.security import TrainingTrace  # noqa: E402


def export_traces(output_path: Path, *, accepted_only: bool = False) -> int:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with SessionLocal() as db:
        q = db.query(TrainingTrace).filter(TrainingTrace.validated_success.is_(True))
        if accepted_only:
            q = q.filter(TrainingTrace.user_accepted.is_(True))
        rows = q.order_by(TrainingTrace.created_at.asc()).all()
        with output_path.open("w", encoding="utf-8") as fh:
            for row in rows:
                sample = {
                    "messages": [
                        {
                            "role": "system",
                            "content": f"You are PACT V2 planner for role '{row.user_role}'. Output valid PACT plan JSON only.",
                        },
                        {"role": "user", "content": row.input_prompt_redacted},
                        {"role": "assistant", "content": json.dumps(row.output_json, ensure_ascii=False)},
                    ],
                    "meta": {
                        "trace_id": row.id,
                        "trace_type": row.trace_type,
                        "provider_used": row.provider_used,
                    },
                }
                fh.write(json.dumps(sample, ensure_ascii=False) + "\n")
                count += 1
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="data/pact_training_traces.jsonl")
    parser.add_argument("--accepted-only", action="store_true")
    args = parser.parse_args()
    total = export_traces(Path(args.out), accepted_only=args.accepted_only)
    print(f"Exported {total} training traces to {args.out}")
