"""Read native job receipts without mistaking vendor diagnostics for JSON."""

import json
from pathlib import Path


def receipt(path):
    text = Path(path).read_text(encoding="utf-8")
    before, marker, body = text.partition("{")
    if not marker or any(
        line.strip()
        not in {
            "",
            "timed out",
            "[Errno 32] Broken pipe",
            "[Errno 104] Connection reset by peer",
            "接收数据异常，请稍后再试。",
        }
        for line in before.splitlines()
    ):
        raise ValueError("Unrecognized command output")
    return json.loads(marker + body)


def published(path):
    data = receipt(path)
    steps = [r for r in data.get("results", []) if r.get("step") == "valuation_metrics"]
    return (
        data.get("status") == "success"
        and len(steps) == 1
        and steps[0].get("status") == "success"
        and not steps[0].get("failed_symbols")
        and (
            data.get("publication_status") in {"published", "unchanged"}
            or steps[0].get("note") == "all symbols already backfilled"
        )
    )


if __name__ == "__main__":
    import sys

    raise SystemExit(0 if published(sys.argv[1]) else 1)
