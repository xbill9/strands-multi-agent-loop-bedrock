"""A stand-in judge that fails every submission, to exercise the fail path of the loop.

Serve it on PORT_BASE+12 (8212) and point the orchestrator's JUDGE_URL at it (or set FAIL_JUDGE=1 with AGENTS=local):
the researcher should run MAX_ROUNDS times, the judge MAX_ROUNDS times, and the content builder never.
"""

import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agents")
)
from strands import Agent

from common import STUB_JUDGE_PORT, model, serve


def make_fail_judge() -> Agent:
    return Agent(
        name="judge",
        description="Stand-in judge that fails every submission.",
        model=model(),
        system_prompt='Reply with exactly this JSON and nothing else: {"status": "fail", "feedback": "Add more detail on the rules."}',
        callback_handler=None,
    )


if __name__ == "__main__":
    serve(make_fail_judge(), STUB_JUDGE_PORT)
