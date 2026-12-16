"""Run the loop over A2A for a list of topics, N times each, one JSON line per run.

    python3 eval/run_batch.py OUT.jsonl N "topic one" "topic two" ...

Needs make local and AWS credentials. Searches per run are the new `web_search` (and `web_search_failed`) lines in
.run/researcher.log (runs are sequential, so each run's lines are its own).
Every line carries the versions it ran on.
"""

import asyncio
import json
import os
import re
import sys
import time
from importlib.metadata import version

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "agents"))
from common import MODEL_ID  # noqa: E402
from orchestrator import REMOTE_FAILURE, read_verdict, run  # noqa: E402

LOG = os.path.join(ROOT, ".run", "researcher.log")
ENV = {p: version(p) for p in ("strands-agents", "a2a-sdk", "boto3")} | {
    "model": MODEL_ID
}


def searches(kind: str = "web_search") -> list[str]:
    """Queries in the researcher log: `web_search` lines are searches that worked, `web_search_failed` the rest."""
    pat = re.compile(rf"\b{kind} query=(.*) (?:pages|status)=")
    with open(LOG, errors="replace") as f:
        return [m.group(1) for m in map(pat.search, f) if m]


def is_json(text: str) -> bool:
    try:
        json.loads(text[text.index("{") : text.rindex("}") + 1])
        return True
    except ValueError:
        return False


async def one(topic: str) -> dict:
    before, failed_before = len(searches()), len(searches("web_search_failed"))
    t0 = time.time()
    _, result, stages = await run(topic)
    judge = [t for n, _, t in stages if n == "judge"]
    course = next((t for n, _, t in stages if n == "content_builder"), "")
    return {
        "topic": topic,
        "status": str(result.status),
        "total_s": round(time.time() - t0, 1),
        "order": [n for n, _, _ in stages],
        "stage_s": [round(s, 1) for _, s, _ in stages],
        "verdicts": [read_verdict(t) for t in judge],
        "judge_json": [is_json(t) for t in judge],
        "judge_replies": judge,
        "remote_failures": [n for n, _, t in stages if t == REMOTE_FAILURE],
        "searches": searches()[before:],
        "failed_searches": searches("web_search_failed")[failed_before:],
        "course_chars": len(course),
        "course_h1": course.lstrip().startswith("# "),
        "course_h2": sum(1 for line in course.splitlines() if line.startswith("## ")),
        "env": ENV,
    }


def main(out: str, n: int, topics: list[str]) -> None:
    with open(out, "a") as f:
        for i in range(n):
            for topic in topics:
                rec = asyncio.run(one(topic)) | {"rep": i + 1}
                f.write(json.dumps(rec) + "\n")
                f.flush()
                print(
                    rec["topic"],
                    rec["rep"],
                    rec["total_s"],
                    rec["verdicts"],
                    len(rec["searches"]),
                    rec["course_chars"],
                    flush=True,
                )


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]), sys.argv[3:])
