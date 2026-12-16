"""Web app: the ADK course-creator frontend, unchanged, over the Strands graph.

Same protocol as the ADK app: POST /api/chat_stream returns NDJSON lines,
{"type": "progress", ...} while the graph runs and one {"type": "result", ...}.
"""

import json
import logging
import os
import sys

from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "agents"))
from common import WEB_PORT
from orchestrator import REMOTE_FAILURE, build_graph, node_text, verdict

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("app")
app = FastAPI()

START = {
    "researcher": "🔍 Researcher is gathering information...",
    "judge": "⚖️ Judge is evaluating findings...",
    "content_builder": "✍️ Content Builder is writing the course...",
}


class SimpleChatRequest(BaseModel):
    message: str
    user_id: str = "test_user"
    session_id: str | None = None


def line(kind: str, text: str) -> str:
    return json.dumps({"type": kind, "text": text}) + "\n"


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.post("/api/chat_stream")
async def chat_stream(request: SimpleChatRequest):
    graph = build_graph()  # one graph per request; graph state is per run

    async def events():
        rounds = 0
        course = ""
        failed = []  # agents whose remote call failed; the graph stops at the first one
        try:
            async for ev in graph.stream_async(request.message):
                kind = ev.get("type")
                if kind == "multiagent_node_start":
                    node = ev["node_id"]
                    if node == "researcher":
                        rounds += 1
                    yield line(
                        "progress",
                        START.get(node, node)
                        + (f" (round {rounds})" if node != "content_builder" else ""),
                    )
                elif kind == "multiagent_node_stop":
                    if node_text(ev["node_result"]) == REMOTE_FAILURE:
                        failed.append(ev["node_id"])
                    elif ev["node_id"] == "judge":
                        yield line(
                            "progress", f"⚖️ Judge verdict: {verdict(graph.state)}"
                        )
                elif kind == "multiagent_result":
                    res = ev["result"].results.get("content_builder")
                    course = node_text(res) if res else ""
        except (
            Exception
        ) as e:  # surface the failure in the UI instead of a hung spinner
            log.exception("graph failed")
            yield line(
                "result", f"# Error\n\nThe pipeline failed: `{type(e).__name__}: {e}`"
            )
            return
        if failed:
            course = f"# Error\n\nThe {failed[0].replace('_', ' ')} failed on the remote side."
        elif not course:
            course = f"# No course\n\nThe judge did not pass the research in {rounds} round(s)."
        log.info("rounds=%d course_chars=%d", rounds, len(course))
        yield line("result", course)

    return StreamingResponse(events(), media_type="application/x-ndjson")


app.mount(
    "/",
    StaticFiles(
        directory=os.path.join(os.path.dirname(__file__), "frontend"), html=True
    ),
    name="frontend",
)

if __name__ == "__main__":
    import uvicorn

    host = os.environ.get("HOST", "127.0.0.1")
    uvicorn.run(app, host=host, port=int(os.environ.get("PORT", WEB_PORT)))
