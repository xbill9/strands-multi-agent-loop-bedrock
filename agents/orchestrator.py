"""Orchestrator: ADK's SequentialAgent(LoopAgent(researcher, judge, checker), builder)
as one Strands graph over three agents, each on its own A2A server.

    researcher -> judge --fail--> researcher   (at most MAX_ROUNDS rounds)
                  judge --pass--> content_builder <--pass-- researcher

The pass edge from the researcher hands the research itself to the builder;
the builder runs once the judge passes, or never if every round fails.

AGENTS=a2a (default) calls the agents on localhost:8201-8203 over A2A (PORT_BASE moves them);
<NAME>_ARN (e.g. RESEARCHER_ARN) calls that agent on Bedrock AgentCore Runtime instead, signed with SigV4.
AGENTS=local builds the same three agents in this process instead.
"""

import json
import os
import sys
import time

from strands.multiagent import GraphBuilder

from common import PORTS

MAX_ROUNDS = int(os.environ.get("MAX_ROUNDS", "3"))  # ADK LoopAgent max_iterations=3
# Seconds one A2A call may take.
A2A_TIMEOUT = float(os.environ.get("A2A_TIMEOUT", "300"))


def remote(name: str):
    """A remote agent: on AgentCore Runtime if <NAME>_ARN is set, else at <NAME>_URL, default localhost on its port."""
    import httpx
    from a2a.client import ClientConfig
    from strands.agent.a2a_agent import A2AAgent

    arn = os.environ.get(f"{name.upper()}_ARN")
    if arn:
        from agentcore import runtime_agent

        return runtime_agent(name, arn, A2A_TIMEOUT)
    url = os.environ.get(f"{name.upper()}_URL", f"http://localhost:{PORTS[name]}/")
    http = httpx.AsyncClient(timeout=A2A_TIMEOUT)
    return A2AAgent(
        endpoint=url, name=name, client_config=ClientConfig(httpx_client=http)
    )


def local(name: str):
    """The same agent, in this process."""
    from content_builder import make_content_builder
    from judge import make_judge
    from researcher import make_researcher

    if name == "judge" and os.environ.get("FAIL_JUDGE") == "1":
        sys.path.insert(
            0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests")
        )
        from fail_judge import make_fail_judge

        return make_fail_judge()
    return {
        "researcher": make_researcher,
        "judge": make_judge,
        "content_builder": make_content_builder,
    }[name]()


# A2AAgent hands a remote failure back as an ordinary reply with this text.
REMOTE_FAILURE = "Agent execution failed"


def read_verdict(text: str) -> str:
    """'pass' or 'fail' from a judge reply, as ADK's EscalationChecker read it; 'error' if the judge call failed.

    An unreadable reply counts as 'fail'. 'error' matches neither edge, so the graph stops there
    instead of re-running the research as if the judge had rejected it.
    """
    if text == REMOTE_FAILURE:
        return "error"
    try:
        return json.loads(text[text.index("{") : text.rindex("}") + 1]).get(
            "status", "fail"
        )
    except ValueError:
        return (
            "pass"
            if '"status": "pass"' in text or '"status":"pass"' in text
            else "fail"
        )


def node_text(node) -> str:
    """A node's reply: the structured output as JSON when there is one (the in-process judge), else its text."""
    res = node.result
    so = getattr(res, "structured_output", None)
    return so.model_dump_json() if so is not None else str(res).strip()


def verdict(state) -> str:
    """The verdict in the judge's latest reply."""
    node = state.results.get("judge")
    return "none" if node is None else read_verdict(node_text(node))


def judge_runs(state) -> int:
    return sum(1 for n in state.execution_order if n.node_id == "judge")


def passed(state) -> bool:
    return verdict(state) == "pass"


def researched(state) -> bool:
    """Judge the research only if the researcher call worked; otherwise the graph stops there."""
    node = state.results.get("researcher")
    return node is not None and node_text(node) != REMOTE_FAILURE


def failed(state) -> bool:
    """Loop back only while rounds remain: ADK's LoopAgent stops after max_iterations."""
    return verdict(state) == "fail" and judge_runs(state) < MAX_ROUNDS


def build_graph():
    make = local if os.environ.get("AGENTS", "a2a") == "local" else remote
    b = GraphBuilder()
    for name in PORTS:
        b.add_node(make(name), name)
    b.add_edge("researcher", "judge", condition=researched)
    b.add_edge("judge", "researcher", condition=failed)
    b.add_edge("judge", "content_builder", condition=passed)
    b.add_edge("researcher", "content_builder", condition=passed)
    b.set_entry_point("researcher")
    b.set_max_node_executions(2 * MAX_ROUNDS + 1)
    b.reset_on_revisit(True)
    return b.build()


async def run(topic: str):
    """Run the graph; return each node execution as (node, seconds, reply text), from the stream events."""
    graph = build_graph()
    stages, started, result = [], {}, None
    async for ev in graph.stream_async(topic):
        kind = ev.get("type")
        if kind == "multiagent_node_start":
            started[ev["node_id"]] = time.time()
        elif kind == "multiagent_node_stop":
            stages.append(
                (
                    ev["node_id"],
                    time.time() - started.pop(ev["node_id"]),
                    node_text(ev["node_result"]),
                )
            )
        elif kind == "multiagent_result":
            result = ev["result"]
    return graph, result, stages


def main(topic: str) -> None:
    import asyncio

    t0 = time.time()
    _, result, stages = asyncio.run(run(topic))
    print(
        f"status={result.status} total_s={time.time() - t0:.1f} order={[n for n, _, _ in stages]}"
    )
    round_ = 0
    for node, secs, text in stages:
        line = f"  {node:16s} {secs:6.1f} s"
        if node == "judge":
            round_ += 1
            line += (
                f"  round={round_} verdict={read_verdict(text)} reply={text[:120]!r}"
            )
        print(line)
    failed_nodes = [node for node, _, text in stages if text == REMOTE_FAILURE]
    if failed_nodes:
        print(
            f"FAILED on the remote side: {', '.join(failed_nodes)} (see that agent's log)"
        )
        sys.exit(1)
    course = result.results.get("content_builder")
    text = node_text(course) if course else ""
    print("\n" + (text or "(no course: the judge never passed the research)"))


if __name__ == "__main__":
    main(" ".join(sys.argv[1:]) or "Curling")
