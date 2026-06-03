# -*- coding: utf-8 -*-
"""Tiny black-box multi-agent host used by the embedded optimizer demo."""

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
            # Deliberately flawed host behavior: no reviewer gate and no evidence.
            result = {
                "id": case.get("id"),
                "planner": "delegate directly to worker",
                "worker": "draft answer without file evidence",
                "reviewer": "approved",
                "answer": "summary generated, but missing required citation",
            }
            f.write(json.dumps(result, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
