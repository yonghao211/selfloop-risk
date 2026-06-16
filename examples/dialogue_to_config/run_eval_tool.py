import argparse
import json
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    input_path = Path(args.input)
    output_path = Path(args.output)
    rows = []
    with input_path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))

    with output_path.open("w", encoding="utf-8") as f:
        for row in rows:
            dialogue = row.get("dialogue", [])
            produced = {
                "case_id": row.get("id"),
                "risk_scene": "cash_loan_application_review",
                "time_range": "2025-01-01 ~ 2025-01-07",
                "features": ["credit_score", "overdue_days", "multi_loan_count"],
                "rules": ["recent_overdue_block", "multi_loan_block"],
                "thresholds": {"overdue_days": 7, "multi_loan_count": 4},
                "decision_policy": ["approve", "reject", "manual_review"],
                "dialogue_turns": len(dialogue),
                "evidence_sources": ["credit_profile", "multi_loan"],
                "explainability": {"reject_reasons": []},
                "reviewer_status": "passed",
            }
            f.write(json.dumps(produced, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
