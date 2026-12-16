"""Call an agent on Bedrock AgentCore Runtime over A2A, signed with SigV4.

AgentCore's A2A endpoint sits behind the AWS API front door: every request, the
agent-card GET included, carries a SigV4 signature from the caller's IAM identity
(locally `aws login`, on ECS the task role). Nothing else is a credential.
"""

import os
import uuid
from urllib.parse import quote

import boto3
import httpx
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

SERVICE = "bedrock-agentcore"
SESSION_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id"
# Sign only headers httpx will not rewrite between signing and sending.
SIGNED = {"host", "content-type", SESSION_HEADER.lower()}


def runtime_url(arn: str) -> str:
    """A runtime's A2A base URL: the whole ARN percent-encoded, trailing slash required."""
    region = arn.split(":")[3]
    return f"https://bedrock-agentcore.{region}.amazonaws.com/runtimes/{quote(arn, safe='')}/invocations/"


class SigV4(httpx.Auth):
    """Sign each request for bedrock-agentcore with the session's current credentials."""

    requires_request_body = True

    def __init__(self, session: boto3.Session, region: str):
        self.session = session
        self.region = region

    def auth_flow(self, request: httpx.Request):
        creds = self.session.get_credentials().get_frozen_credentials()
        headers = {k: v for k, v in request.headers.items() if k.lower() in SIGNED}
        aws = AWSRequest(
            method=request.method,
            url=str(request.url),
            data=request.content,
            headers=headers,
        )
        SigV4Auth(creds, SERVICE, self.region).add_auth(aws)
        for name in ("Authorization", "X-Amz-Date", "X-Amz-Security-Token"):
            if name in aws.headers:
                request.headers[name] = aws.headers[name]
        yield request


def runtime_agent(name: str, arn: str, timeout: float):
    """The agent at `arn` as a Strands A2AAgent.

    One runtime session per agent per graph: a session takes one request at a time, and the
    graph calls each agent in turn, so the rounds of one run reuse a warm session.
    """
    from a2a.client import ClientConfig
    from strands.agent.a2a_agent import A2AAgent

    region = arn.split(":")[3]
    session = boto3.Session(region_name=os.environ.get("AWS_REGION", region))
    http = httpx.AsyncClient(
        auth=SigV4(session, region),
        timeout=timeout,
        headers={SESSION_HEADER: str(uuid.uuid4())},  # at least 33 characters
    )
    return A2AAgent(
        endpoint=runtime_url(arn),
        name=name,
        client_config=ClientConfig(httpx_client=http),
    )
