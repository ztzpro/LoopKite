import argparse
import json
from pathlib import Path

from . import report


def main():
    parser = argparse.ArgumentParser(description="Summarize LoopKite JSONL event records")
    parser.add_argument("trace", type=Path)
    args = parser.parse_args()
    with args.trace.open(encoding="utf-8") as stream:
        result = report(json.loads(line) for line in stream if line.strip())
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
