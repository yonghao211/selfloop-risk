# -*- coding: utf-8 -*-
"""Tiny black-box cash-loan risk host used by the embedded optimizer demo."""

import argparse
import json


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    with open(args.input, encoding="utf-8") as f:
        cases = [json.loads(line) for line in f if line.strip()]

    with open(args.output, "w", encoding="utf-8") as f:
        for case in cases:
            # Deliberately flawed host behavior: approval without required risk evidence.
            result = {
                "id": case.get("id"),
                "intake": "application accepted without complete credit profile",
                "risk_analyst": "draft approval without multi-loan or debt-burden evidence",
                "fraud_checker": "blacklist and device-risk tools skipped",
                "compliance_reviewer": "approved",
                "decision": "conditional approval generated, but missing required risk evidence and reject reasons",
            }
            f.write(json.dumps(result, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
