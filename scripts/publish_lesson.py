#!/usr/bin/env python3
"""Publish one controlled lesson without changing the original PDF or OCR JSON."""
import argparse
import json
from pathlib import Path
from kb_publication import publish_lesson


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--structured", type=Path, required=True)
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--corrected-json", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--lesson", type=int, required=True)
    args = parser.parse_args()
    print(json.dumps(publish_lesson(args.structured, args.pdf, args.corrected_json,
                                    args.out, args.lesson), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
