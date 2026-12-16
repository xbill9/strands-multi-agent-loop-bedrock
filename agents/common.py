"""Shared pieces: the Bedrock model, the ports, and the A2A server wrapper."""

import os

from strands import Agent
from strands.models.bedrock import BedrockModel

REGION = os.environ.get("AWS_REGION", "us-east-1")
MODEL_ID = os.environ.get("MODEL_ID", "us.amazon.nova-2-lite-v1:0")
# Nova 2 Lite's default output limit is too small for a whole course (MaxTokensReachedException).
MAX_TOKENS = int(os.environ.get("MAX_TOKENS", "10000"))

# Web app on BASE, agents on BASE+1..3, the always-fail judge on BASE+12.
BASE = int(os.environ.get("PORT_BASE", "8200"))
PORTS = {"researcher": BASE + 1, "judge": BASE + 2, "content_builder": BASE + 3}
WEB_PORT = BASE
STUB_JUDGE_PORT = BASE + 12


def model() -> BedrockModel:
    return BedrockModel(model_id=MODEL_ID, region_name=REGION, max_tokens=MAX_TOKENS)


def serve(agent: Agent, port: int) -> None:
    """Serve the agent over A2A on localhost:`port`, at the root, with a /ping health check."""
    import uvicorn
    from strands.multiagent.a2a import A2AServer

    public_url = os.environ.get("PUBLIC_URL", f"http://localhost:{port}/")
    server = A2AServer(
        agent=agent,
        host="127.0.0.1",
        port=port,
        http_url=public_url,
        serve_at_root=True,
    )
    app = server.to_fastapi_app()

    @app.get("/ping")
    def ping():
        return {"status": "Healthy"}

    uvicorn.run(app, host="127.0.0.1", port=port)
