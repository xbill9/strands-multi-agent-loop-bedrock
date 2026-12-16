---
title: "A Strands Multi-Agent Loop on Bedrock AgentCore, With IAM Between Every Agent"
published: false
description: "Three Strands Agents A2A servers deployed to Amazon Bedrock AgentCore Runtime from a code zip, with the web app on Amazon ECS Express Mode. Every call between them is signed with SigV4. Ten runs: 10 courses, a median of 18.9 s, and the judge's loop back to the researcher ran once."
tags: aws, strands, a2a, agents
cover_image: https://raw.githubusercontent.com/xbill9/strands-multi-agent-loop-bedrock/main/docs/devto-cover.3123ae40.jpg
---

A course-creator loop of three Strands Agents runs on Amazon Bedrock AgentCore Runtime, one A2A runtime per agent, and its web app runs on Amazon ECS Express Mode. Every call from the web app to an agent is signed with SigV4 from the task's IAM role, and the role holds no other permission. Over ten runs the loop wrote 10 courses in a median of 18.9 seconds, and in one run the judge sent the research back for a second round.

The agents deploy from a zip of Python code and arm64 wheels, with no container and no Docker on the build machine. The web app image is built in AWS CodeBuild. A run typed into the web app in a browser came back with a course.

This article provides a step by step deployment guide for a Strands Agents multi-agent loop on Amazon Nova 2 Lite to Bedrock AgentCore Runtime and ECS Express Mode. The same graph, prompts and ten-run batch ran first with the agents on the local machine, which gives the comparison.

https://github.com/xbill9/strands-multi-agent-loop-bedrock

---

#### The Findings

**AgentCore runs a Strands A2A server as it is.** Each agent is Strands' own `A2AServer`, bound to `0.0.0.0:9000` at the root path with a `/ping` route. The only additions are three environment variables set by the deploy.

**The agent card has to name the runtime's URL.** Strands' `A2AAgent` sends its messages to the URL in the card it fetches. Each runtime is created, then updated with its own invocation URL as `PUBLIC_URL`, and the card served on AWS advertises it.

**IAM is the whole credential story.** The web app's task role may call `InvokeAgentRuntime` and `GetAgentCard` on three runtime ARNs. It has no Bedrock permission; the agents' own execution role calls Nova 2 Lite.

**The loop runs the same on AWS.** 10 of 10 courses, every judge reply JSON, every run searched Wikipedia from inside AgentCore. The median run took 18.9 s against 12.4 s with the agents on the local machine.

- 🟢 A code zip of 46.8 MB deploys an agent: no container, no local Docker.
- 🟢 The fail path stops after three rounds with no course, on AgentCore, in 22.5 s.
- 🟢 A topic typed into the web app in a browser produced a course of 5,647 characters.
- ⚠️ Creating four runtimes, each followed by the update that sets its URL, took 33 minutes.

---

#### At This Point You Should Have…

- An AWS account with Bedrock access to Amazon Nova 2 Lite in us-east-1, and `aws login`
- `python3` with `strands-agents[a2a]` 1.70.0 and `a2a-sdk` 0.3.26 (`make install`, no virtualenv)
- The two IAM roles ECS Express Mode uses, `ecsTaskExecutionRole` and `ecsInfrastructureRoleForExpressServices`
- `zip`; no Docker, Node or AgentCore CLI is needed
- A clone of [strands-multi-agent-loop-bedrock](https://github.com/xbill9/strands-multi-agent-loop-bedrock)

---

#### Step 1 — The Loop

Three agents and a graph. The researcher searches Wikipedia, the judge returns a JSON verdict on the research, and the content builder writes the course once the judge passes. A failed verdict sends the research back to the researcher, at most three rounds:

```plaintext
researcher -> judge --fail--> researcher   (at most MAX_ROUNDS rounds)
              judge --pass--> content_builder <--pass-- researcher
```

The orchestrator is a Strands `Graph` whose nodes are `A2AAgent`s, one per agent server. Locally the servers listen on `:8201` to `:8203` and the web app on `:8200`:

```plaintext
$ cat results/host.txt
Python 3.14.11
a2a-sdk                                  0.3.26
boto3                                    1.45.0
botocore                                 1.45.0
fastapi                                  0.136.3
httpx                                    0.29.0
strands-agents                           1.70.0
uvicorn                                  0.54.0
aws-cli/2.44.1 Python/3.14.10 Linux/7.4.0-rc7-xbill-hsw+ exe/x86_64.debian
model us.amazon.nova-2-lite-v1:0 region us-east-1
```

---

#### Step 2 — Serving an Agent the Way AgentCore Expects

AgentCore's A2A contract is a server on `0.0.0.0`, port 9000, at the root path, with `GET /ping` answering `{"status": "Healthy"}`. Strands' `A2AServer` already serves at the root, so `serve()` reads its host, port and public URL from the environment and keeps the local defaults:

```python
host = os.environ.get("HOST", "127.0.0.1")
port = int(os.environ.get("AGENT_PORT", port))
public_url = os.environ.get("PUBLIC_URL", f"http://localhost:{port}/")
server = A2AServer(
    agent=agent,
    host=host,
    port=port,
    http_url=public_url,
    serve_at_root=True,
)
app = server.to_fastapi_app()

@app.get("/ping")
def ping():
    return {"status": "Healthy"}
```

`make local` runs the same files on the local machine with nothing set.

---

#### Step 3 — Packaging Without a Container

AgentCore's direct code deployment runs a Python file from a zip in S3. The runtime is arm64, so the dependencies go in as aarch64 wheels for Python 3.14, which pip fetches from an x86 machine with `--platform`:

```bash
python3 -m pip install --target pkg \
  --platform manylinux2014_aarch64 --platform manylinux_2_28_aarch64 \
  --implementation cp --python-version 3.14 --only-binary=:all: \
  'strands-agents[a2a]==1.70.0' 'a2a-sdk[http-server]==0.3.26' boto3 'botocore[crt]' httpx uvicorn
```

`infra/agentcore.py` copies `agents/*.py` and the always-fail judge beside them, with no `__pycache__` and every file at mode 644. One zip serves all four runtimes; each runtime names its own entry file:

```plaintext
package .run/agentcore-build/agents.zip: 46.8 MB
```

---

#### Step 4 — Creating the Runtimes

One boto3 call per agent, `bedrock-agentcore-control` `create_agent_runtime`. With no `authorizerConfiguration`, inbound calls are authenticated with IAM:

```python
spec = dict(
    agentRuntimeArtifact={
        "codeConfiguration": {
            "code": {"s3": {"bucket": BUCKET, "prefix": key}},
            "runtime": "PYTHON_3_14",
            "entryPoint": [entry],
        }
    },
    roleArn=role_arn,
    networkConfiguration={"networkMode": "PUBLIC"},
    protocolConfiguration={"serverProtocol": "A2A"},
    environmentVariables=env,
)
```

`env` holds `HOST=0.0.0.0`, `AGENT_PORT=9000`, the model ID and the region. `PUBLIC` network mode gives the researcher its route to the Wikipedia API.

The execution role trusts `bedrock-agentcore.amazonaws.com` for this account only, and allows three things: `bedrock:InvokeModel` on Nova 2 Lite and its `us.` inference profile, CloudWatch Logs in us-east-1, and `s3:GetObject` on the code bucket.

```plaintext
$ time python3 infra/agentcore.py deploy
package .run/agentcore-build/agents.zip: 46.8 MB
researcher       READY        version 2
judge            READY        version 2
content_builder  READY        version 2
fail_judge       READY        version 2
ARNs in .run/agentcore.json

real	33m0.850s
```

---

#### Step 5 — The Agent Card Names the Runtime

A runtime's A2A address is the AgentCore endpoint with the whole ARN percent-encoded and a trailing slash:

```python
def runtime_url(arn: str) -> str:
    region = arn.split(":")[3]
    return f"https://bedrock-agentcore.{region}.amazonaws.com/runtimes/{quote(arn, safe='')}/invocations/"
```

The ARN exists only after `create_agent_runtime` returns, so the deploy creates each runtime, waits for `READY`, and updates it with `PUBLIC_URL` set to that address. Version 2 of each runtime is that update. The researcher's card, as the web app fetched it on AWS:

```json
{
  "description": "Gathers information on a topic using web search.",
  "name": "researcher",
  "preferredTransport": "JSONRPC",
  "protocolVersion": "0.3.0",
  "url": "https://bedrock-agentcore.us-east-1.amazonaws.com/runtimes/arn%3Aaws%3Abedrock-agentcore%3Aus-east-1%3AACCOUNT_ID%3Aruntime%2Fstrands_loop_researcher-1yS5ob57T4/invocations/",
  "version": "0.0.1"
}
```

---

#### Step 6 — Signing Every A2A Call

Every request to the runtime, the card `GET` included, carries a SigV4 signature for the `bedrock-agentcore` service. `agents/agentcore.py` is an `httpx.Auth` that signs with whatever credentials boto3 finds: `aws login` on a laptop, the task role on ECS.

```python
class SigV4(httpx.Auth):
    requires_request_body = True

    def auth_flow(self, request: httpx.Request):
        creds = self.session.get_credentials().get_frozen_credentials()
        headers = {k: v for k, v in request.headers.items() if k.lower() in SIGNED}
        aws = AWSRequest(method=request.method, url=str(request.url), data=request.content, headers=headers)
        SigV4Auth(creds, SERVICE, self.region).add_auth(aws)
        for name in ("Authorization", "X-Amz-Date", "X-Amz-Security-Token"):
            if name in aws.headers:
                request.headers[name] = aws.headers[name]
        yield request
```

`SIGNED` holds `host`, `content-type` and the runtime session header, the headers httpx leaves alone between signing and sending. The client sets `X-Amzn-Bedrock-AgentCore-Runtime-Session-Id` to a fresh UUID per agent per graph run, so the rounds of one run reuse a warm session.

`RESEARCHER_ARN`, `JUDGE_ARN` and `CONTENT_BUILDER_ARN` switch the orchestrator from `localhost` to the runtimes. The graph itself is unchanged.

---

#### Step 7 — The Fail Path on AgentCore

The fourth runtime is a judge that fails everything. Pointing `JUDGE_ARN` at it runs the loop to its limit:

```plaintext
$ make aws-test-fail
status=Status.COMPLETED total_s=22.5 order=['researcher', 'judge', 'researcher', 'judge', 'researcher', 'judge']
  researcher          7.7 s
  judge               3.8 s  round=1 verdict=fail reply='```json\n{"status": "fail", "feedback": "Add more detail on the rules."}\n```'
  researcher          4.2 s
  judge               0.6 s  round=2 verdict=fail reply='```json\n{"status": "fail", "feedback": "Add more detail on the rules."}\n```'
  researcher          4.4 s
  judge               1.1 s  round=3 verdict=fail reply='{"status": "fail", "feedback": "Add more detail on the rules."}'

(no course: the judge never passed the research)
```

The researcher's log on AgentCore shows the judge's feedback reaching the search:

```plaintext
INFO:researcher:web_search query='Curling' pages=4 secs=1.0
INFO:researcher:web_search query='curling rules' pages=4 secs=0.2
INFO:researcher:web_search query='curling rules' pages=4 secs=0.2
```

---

#### Step 8 — Ten Runs Against AgentCore

The local batch's five topics, twice each, from the same machine against the runtimes:

```plaintext
$ make aws-batch; python3 eval/summary.py results/aws-batch.jsonl
runs: 10  env: a2a-sdk 0.3.26, boto3 1.45.0, model us.amazon.nova-2-lite-v1:0, strands-agents 1.70.0
course written: 10 of 10
remote failures: 0 of 10
rounds per run: {1: 9, 2: 1}
passed in round 1: 9 of 10
judge replies with a JSON verdict: 11 of 11
verdicts: pass 10 of 11, fail 1 of 11, error 0 of 11
researcher calls: 11, web_search calls: 18, runs with no search: 0
failed web_search calls: 0
course has one H1 first: 10 of 10
course H2 sections: min 5, max 12
course characters: min 4297, median 7063.5, max 11327
total s per run: min 14.5, median 18.9, max 34.5
researcher s per call: n 11, min 4.1, median 6.3, max 14.2
judge s per call: n 11, min 1.4, median 2.8, max 3.8
content_builder s per call: n 10, min 5.9, median 7.8, max 14.4
```

The loop back to the researcher ran once. Curling, second repeat, failed round 1:

```plaintext
{"status":"fail","feedback":"The provided information gives a basic overview of curling as a sport but lacks specific elements required to develop a high-quality course. Key missing components include:\n\n1. **Learning Objectives**: ...
```

The researcher searched eight more times for course design and curriculum, the judge passed round 2, and the course came out at 9,851 characters in 34.5 s. The other nine runs passed round 1.

---

#### 🔎 Tip: Count From the Logs the Agent Writes

On AgentCore the researcher's log lines go to CloudWatch, in `/aws/bedrock-agentcore/runtimes/<runtime id>-DEFAULT`. The batch records each run's start and end time and reads the `web_search` lines in that window with `filter_log_events`, after a 30-second wait for the logs to arrive.

A window holds every call to that runtime, from any caller. One search in the Curling run's window, `'history of the bicycle'`, came two seconds after a web app request on another runtime session, and the record lists it as excluded with that reason.

---

#### Step 9 — The Web App on ECS Express Mode

The web app is the FastAPI server and the same graph, so it calls the runtimes exactly as the terminal does. The image is `python:3.14-slim` from the ECR Public mirror of Docker Hub's official images:

```dockerfile
FROM public.ecr.aws/docker/library/python:3.14-slim
RUN pip install --no-cache-dir 'strands-agents[a2a]>=1.70.0' 'a2a-sdk>=0.3.26,<0.4' boto3 fastapi httpx uvicorn
WORKDIR /srv
COPY agents agents
COPY app app
ENV HOST=0.0.0.0 PORT=8080 PYTHONUNBUFFERED=1
WORKDIR /srv/app
EXPOSE 8080
CMD ["python3", "main.py"]
```

`infra/app.sh` zips the source to S3, and a CodeBuild project with privileged mode builds and pushes it to ECR. Then one call creates the service, with the three runtime ARNs in the environment:

```bash
aws ecs create-express-gateway-service --region "$REGION" --service-name "$SERVICE" \
  --execution-role-arn "arn:aws:iam::$ACCOUNT:role/ecsTaskExecutionRole" \
  --infrastructure-role-arn "arn:aws:iam::$ACCOUNT:role/ecsInfrastructureRoleForExpressServices" \
  --task-role-arn "arn:aws:iam::$ACCOUNT:role/$TASK_ROLE" \
  --health-check-path /healthz --cpu 512 --memory 1024 \
  --scaling-target '{"minTaskCount":1,"maxTaskCount":1}' \
  --primary-container "$container"
```

The task role's one policy:

```json
{"Effect": "Allow",
 "Action": ["bedrock-agentcore:InvokeAgentRuntime", "bedrock-agentcore:GetAgentCard"],
 "Resource": ["<researcher ARN>", "<researcher ARN>/*", "<judge ARN>", "<judge ARN>/*",
              "<content builder ARN>", "<content builder ARN>/*"]}
```

The `/*` entries cover `<runtime ARN>/runtime-endpoint/DEFAULT`, which AgentCore checks as well as the bare ARN.

Express Mode returns an HTTPS URL on `*.ecs.us-east-1.on.aws` behind a load balancer. The streaming endpoint, driven with curl on the bicycle topic, answered in 22.3 s. Each NDJSON line's type, length and opening:

```plaintext
progress 50 🔍 Researcher is gathering information... (round 1)
progress 44 ⚖️ Judge is evaluating findings... (round 1)
progress 22 ⚖️ Judge verdict: pass
progress 43 ✍️ Content Builder is writing the course...
result 7966 # The History of the Bicycle |  | ## Course Overview   | This course offers a deep div
```

---

#### Step 10 — Through the Browser

"turducken", typed into the web app's form in a browser. The web app's log shows each agent's card fetched and its message sent, all signed by the task role (ARNs shortened, the judge's and builder's card fetches left out):

```plaintext
16:52:52 INFO:     172.31.79.57:38550 - "POST /api/chat_stream HTTP/1.1" 200 OK
16:52:54 INFO:httpx:HTTP Request: GET https://bedrock-agentcore.us-east-1.amazonaws.com/runtimes/...strands_loop_researcher-1yS5ob57T4/invocations/.well-known/agent-card.json "HTTP/1.1 200 OK"
16:52:54 INFO:httpx:HTTP Request: POST https://bedrock-agentcore.us-east-1.amazonaws.com/runtimes/...strands_loop_researcher-1yS5ob57T4/invocations/ "HTTP/1.1 200 OK"
16:53:03 INFO:httpx:HTTP Request: POST https://bedrock-agentcore.us-east-1.amazonaws.com/runtimes/...strands_loop_judge-rmQ1DbAByq/invocations/ "HTTP/1.1 200 OK"
16:53:06 INFO:httpx:HTTP Request: POST https://bedrock-agentcore.us-east-1.amazonaws.com/runtimes/...strands_loop_content_builder-GP4g7J6g7w/invocations/ "HTTP/1.1 200 OK"
16:53:10 INFO:app:rounds=1 course_chars=5647
16:53:10 INFO:     172.31.79.57:38550 - "GET /course.html HTTP/1.1" 200 OK
```

And the researcher's log on AgentCore, at the same moment:

```plaintext
16:52:55 INFO:researcher:web_search query='turducken' pages=4 secs=0.2
```

The course page opened at 16:53:10, 18 seconds after the request by the log's clock.

---

#### Step 11 — Teardown

```plaintext
$ make aws-destroy
deleted strands-loop-app
deleted researcher
deleted judge
deleted fail_judge
deleted content_builder
```

The code bucket, the ECR repository and the CodeBuild project go with `aws s3 rb --force`, `aws ecr delete-repository --force` and `aws codebuild delete-project`. The IAM roles cost nothing and stay for the next deploy.

---

#### Compare and Contrast

The same ten runs, Nova 2 Lite in both, driven from the same machine:

| | Agents on this machine | Agents on AgentCore |
| :--- | ---: | ---: |
| Courses written | 10 of 10 | 10 of 10 |
| Passed on round 1 | 10 of 10 | 9 of 10 |
| Median run | 12.4 s | 18.9 s |
| Researcher, median call | 4.5 s | 6.3 s |
| Judge, median call | 1.2 s | 2.8 s |
| Content builder, median call | 6.2 s | 7.8 s |
| Fail path, three rounds | 19.6 s | 22.5 s |

- **Agents on this machine.** 🟢 Fastest: a median run of 12.4 s. ⚠️ Every agent runs on one machine with one set of AWS credentials. ⚠️ The judge passed all ten on round 1, so the loop back never ran.
- **Agents on AgentCore.** 🟢 Each agent is its own runtime with its own role, reachable only with IAM. 🟢 The web app holds no Bedrock permission. ⚠️ Each call to an agent takes 1.6 s to 1.8 s longer at the median (the differences of the medians above). ⚠️ A first deploy of four runtimes takes 33 minutes.

---

#### So, Which One?

For a loop that people use from a web page, AgentCore for the agents and ECS Express Mode for the web app. Each agent gets its own role and its own log group, the web app can reach three ARNs and nothing else, and no container image is built for the agents.

The local setup stays the place to change prompts and run the batch: 12.4 s a run, and no deploy between edits. The same files run in both, switched by three environment variables.

---

#### Summary

The goal of this article was to deploy a Strands Agents multi-agent loop to AWS with IAM as the only credential between its parts. The key to the solution was AgentCore Runtime's A2A protocol, which serves Strands' own `A2AServer` from a code zip, an agent card that names the runtime's URL, and a SigV4-signed httpx client in the caller. The AgentCore results were:

- 🟢 10 of 10 courses over ten runs, a median of 18.9 s per run.
- 🟢 The judge's loop back to the researcher ran once and passed round 2.
- 🟢 11 of 11 judge replies were JSON; 18 Wikipedia searches from AgentCore, none failed.
- 🟢 The fail path stops after three rounds with no course in 22.5 s.
- 🟢 The web app on ECS Express Mode wrote a course for a topic typed in a browser.
- ⚠️ Each agent call takes longer than on the local machine; the median run grows from 12.4 s to 18.9 s.
- ⚠️ A first deploy of four runtimes took 33 minutes.

Scope: one region (us-east-1), one model (`us.amazon.nova-2-lite-v1:0`) at default sampling, Strands Agents 1.70.0 and a2a-sdk 0.3.26, ten runs per column on 2026-12-16. Both batches were driven from the same machine outside AWS, so the AgentCore times include the trip to us-east-1 and back for every call. The web app ran as one task of 0.5 vCPU and 1 GB; one curl run and one browser run went through it, and its load was not measured.

The strategy for deploying a Strands Agents multi-agent loop to Bedrock AgentCore Runtime and ECS Express Mode was validated with an incremental step by step approach.

---

#### References

- [strands-multi-agent-loop-bedrock on GitHub](https://github.com/xbill9/strands-multi-agent-loop-bedrock)
- [Deploy A2A servers in AgentCore Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-a2a.html)
- [AgentCore A2A protocol contract](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-a2a-protocol-contract.html)
- [AgentCore direct code deployment for Python](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-get-started-code-deploy-python.html)
- [Amazon ECS Express Mode](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/express-service-overview.html)
- [CodeBuild Docker sample](https://docs.aws.amazon.com/codebuild/latest/userguide/sample-docker.html)
- [Strands Agents SDK for Python](https://github.com/strands-agents/sdk-python)
- [strands-agentcore-a2a-iam: one Strands A2A agent on AgentCore with IAM](https://github.com/xbill9/strands-agentcore-a2a-iam)

Hope you enjoyed it!
