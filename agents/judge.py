"""Judge: same instruction and the same JudgeFeedback schema as the ADK judge."""

import os
from typing import Literal

from pydantic import BaseModel, Field
from strands import Agent

from common import PORTS, model, serve


# Forced structured-output attempts per call, as in the Gemma 4 sibling, where the model sometimes answered
# in prose even with the JudgeFeedback tool forced; with no limit Strands raises StructuredOutputException
# and the A2A call fails. At the limit the reply is the model's text, which the orchestrator reads as ADK's
# EscalationChecker did (no "status": "pass" -> fail).
ATTEMPTS = int(os.environ.get("JUDGE_ATTEMPTS", "3"))


class JudgeFeedback(BaseModel):
    """Structured feedback from the Judge agent."""

    status: Literal["pass", "fail"] = Field(
        description="Whether the research is sufficient ('pass') or needs more work ('fail')."
    )
    feedback: str = Field(
        description="Detailed feedback on what is missing or needs clarification if status is 'fail'. If 'pass', a brief confirmation."
    )


class JudgeAgent(Agent):
    """An Agent whose calls carry a structured-output attempt limit unless the caller sets one.

    The limit is a per-call argument, and the A2A executor and the graph make the call.
    """

    def stream_async(self, *args, limits=None, **kwargs):
        return super().stream_async(
            *args, limits=limits or {"structured_output_attempts": ATTEMPTS}, **kwargs
        )


def make_judge() -> Agent:
    return JudgeAgent(
        name="judge",
        model=model(),
        description="Evaluates research findings for completeness and accuracy.",
        system_prompt="""
    You are a strict editor and fact-checker.
    Evaluate the 'research_findings' against the user's original request.
    Determine if the findings are sufficient to create a high-quality course.
    If they are good enough, output status='pass'.
    If they are missing key information, are too vague, or likely inaccurate, output status='fail' and provide specific, constructive 'feedback' on what to research next.
    """,
        structured_output_model=JudgeFeedback,
        callback_handler=None,
    )


if __name__ == "__main__":
    serve(make_judge(), PORTS["judge"])
