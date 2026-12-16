# Strands Agents multi-agent loop on Amazon Nova 2 Lite (Bedrock)

The course creator from [multi-agent-loop](https://github.com/xbill9/multi-agent-loop) (researcher, judge, content builder, up to three research rounds) on [Strands Agents](https://github.com/strands-agents/sdk-python), with the model on Amazon Bedrock. Sibling of [strands-multi-agent-loop-gemma4-local](https://github.com/xbill9/strands-multi-agent-loop-gemma4-local): same graph, prompts, search tool, A2A servers, web app and ten-run batch, with Gemma 4 E2B on a laptop CPU swapped for Nova 2 Lite.

- **Model:** `us.amazon.nova-2-lite-v1:0` (inference profile), us-east-1, through Strands `BedrockModel`, `max_tokens` 10000.
- **Agents:** three A2A servers on `:8201`-`:8203`; the orchestrator is a Strands `Graph` that calls them over A2A.
- **Search:** `web_search`, the Wikipedia API (no key): lead section of the top four articles with their URLs.
- **Web app:** the original ADK frontend on `:8200`.
- **On AWS:** each agent is an A2A runtime on Amazon Bedrock AgentCore Runtime, deployed from a code zip with IAM inbound auth; the web app runs on Amazon ECS Express Mode and signs its A2A calls with SigV4 from its task role.

## Run it

```
make install             # packages into python3 (no venv)
aws login                # Bedrock access in us-east-1
make local               # agents on :8201-8203, UI at http://localhost:8200
make run TOPIC=Curling   # one run in the terminal, over A2A
make run-inproc          # the same graph with the agents in this process
make batch; make summary # five topics twice each, over A2A
make test                # offline tests
make test-fail-a2a       # a judge that fails everything: three rounds, no course
make down
```

`PORT_BASE` (default 8200) moves every port.

## Deploy to AWS

```
make aws-agents          # four AgentCore runtimes: researcher, judge, content builder, always-fail judge
make aws-run TOPIC=Curling   # one run from here against them, signed with SigV4
make aws-test-fail       # the fail path against the always-fail judge on AgentCore
make aws-batch           # the ten-run batch against AgentCore into results/aws-batch.jsonl
make aws-app             # web app image built in CodeBuild, run on ECS Express Mode; prints the URL
make aws-destroy         # delete the ECS service and the runtimes
```

- **Agents:** `infra/agentcore.py` zips `agents/` with its dependencies as arm64 Python 3.14 wheels and creates one runtime per agent (`PYTHON_3_14`, protocol `A2A`, port 9000, public network for the Wikipedia search). No container and no local Docker. The execution role may invoke Nova 2 Lite, write its logs and read the zip.
- **Agent card:** each runtime gets `PUBLIC_URL` set to its own invocation URL, `https://bedrock-agentcore.us-east-1.amazonaws.com/runtimes/<ARN, percent-encoded>/invocations/`. Strands' `A2AAgent` sends messages to the URL in the card, so a card advertising `localhost` would send them nowhere.
- **Callers:** `<NAME>_ARN` (e.g. `RESEARCHER_ARN`) switches the orchestrator from `http://localhost` to the runtime, through `agents/agentcore.py`: an httpx client that signs every request, the card GET included, for `bedrock-agentcore`. Each agent gets one runtime session per graph run, so the rounds of a run reuse a warm session.
- **Web app:** `infra/app.sh` builds the `Dockerfile` in CodeBuild, pushes it to ECR and creates the Express Mode service (one task, 0.5 vCPU, 1 GB, health check `/healthz`). Its task role may call `InvokeAgentRuntime` and `GetAgentCard` on the three runtimes and nothing else; it holds no Bedrock permission.
- **Logs:** the agents log to `/aws/bedrock-agentcore/runtimes/<runtime id>-DEFAULT`; the batch reads the researcher's searches from there.

## What changed from the Gemma 4 version

- **Model:** `BedrockModel` in `agents/common.py`. `max_tokens` is 10000 because Nova 2 Lite's default output limit stops a course part way (`MaxTokensReachedException`, found in [strands-bedrock-research-loop](https://github.com/xbill9/strands-bedrock-research-loop)).
- **No empty-turn retry:** that wrapper was for Gemma 4 E2B ending a turn with no text and no tool call.
- **Search User-Agent:** Wikimedia answers `403 Forbidden` ("Please respect our robot policy") to httpx with a bare client name; curl with the same name gets through over HTTP/2. The User-Agent now carries this repo's URL, as Wikimedia's policy asks, and gets `200`. A failed search is logged as `web_search_failed` and counted by the batch.
- **Strands version:** released Strands 1.70.0 with `a2a-sdk` 0.3.26. The Gemma sibling ran an unmerged A2A 1.x build (PR #3923, based on 1.67.0); merging that PR onto 1.70.0 conflicts in the A2A executor and converters.
- **A2A timeout:** 300 s per call (900 s on the CPU).

## Runs

`make batch` ran the Gemma sibling's five topics twice each over A2A into `results/batch.jsonl`; `eval/summary.py` counts them (`docs/evidence/batch-summary.txt`):

- 🟢 10 of 10 runs wrote a course; no A2A call failed.
- 🟢 Every run searched once and every search returned articles.
- ⚠️ The judge passed on round 1 in all 10 runs, so the loop back to the researcher never ran in the batch. "Create a course about the history of the bicycle", which failed three rounds in both Gemma runs, passed on round 1 here both times.
- 🟢 10 of 10 judge replies were JSON.
- 🟢 Median 12.4 s per run (10.1 to 17.3): researcher 4.5 s, judge 1.2 s, content builder 6.2 s (medians). Courses of 4,742 to 7,572 characters with 5 to 10 `##` sections.

`make test-fail-a2a` (a judge that fails everything) stops after three rounds with no course in 19.6 s; the follow-up searches were `'curling rules'` after the judge asked for more on the rules (`docs/evidence/test-fail-a2a.txt`). One run through the web app's stream on the bicycle topic: judge pass on round 1, then the course (`docs/evidence/ui-stream-bicycle.ndjson`).

### On AWS

`make aws-batch` ran the same ten from this machine against the agents on AgentCore (`docs/evidence/aws-batch-summary.txt`):

- 🟢 10 of 10 runs wrote a course; no A2A call failed.
- 🟢 The loop back to the researcher ran once: Curling, rep 2, failed round 1 ("lacks specific elements required to develop a high-quality course") and passed round 2; the run made nine searches in all.
- 🟢 11 of 11 judge replies were JSON; 18 searches, none failed, every run searched.
- 🟢 Median 18.9 s per run (14.5 to 34.5): researcher 6.3 s, judge 2.8 s, content builder 7.8 s (medians).
- ⚠️ One search seen in the Curling rep 2 window came from a web app request made at the same time; it is excluded and noted in that record.

`make aws-test-fail` stops after three rounds with no course in 22.5 s (`docs/evidence/aws-test-fail.txt`). Through the deployed web app (`POST /api/chat_stream` on the Express Mode URL), the bicycle topic passed round 1 and returned a 7,966-character course in 22.3 s (`docs/evidence/aws-ui-stream-bicycle.ndjson`).

| | Gemma 4 E2B, laptop CPU | Nova 2 Lite, agents local | Nova 2 Lite, agents on AgentCore |
|---|---|---|---|
| Courses written | 8 of 10 | 10 of 10 | 10 of 10 |
| Passed on round 1 | 3 of 10 | 10 of 10 | 9 of 10 |
| Median run | 244.8 s | 12.4 s | 18.9 s |
| Fail path, three rounds | 84.4 s | 19.6 s | 22.5 s |

Scope: one region, one model, default sampling, ten runs per column on Strands 1.70.0, a2a-sdk 0.3.26 (`results/host.txt`); the AgentCore runs were driven from the same machine, so their times include the trip to us-east-1. The Gemma column is from the sibling repo's batch on its own machine.

## Article

- [A Strands Multi-Agent Loop on Bedrock AgentCore, With IAM Between Every Agent](https://dev.to/aws-builders/a-strands-multi-agent-loop-on-bedrock-agentcore-with-iam-between-every-agent-4m85) (dev.to, AWS Community Builders): the AWS deployment step by step; source in `docs/devto-strands-multi-agent-loop-agentcore.md`.
  Also on [AWS Builder Center](https://builder.aws.com/content/3NZhORPrkU8Q3ot1m7M47dw9DDr/a-strands-multi-agent-loop-on-bedrock-agentcore-with-iam-between-every-agent), [Medium](https://xbill999.medium.com/a-strands-multi-agent-loop-on-bedrock-agentcore-with-iam-between-every-agent-8123ab0e9105), [Substack](https://xbill9.substack.com/p/a-strands-multi-agent-loop-on-bedrock) and [LinkedIn](https://www.linkedin.com/pulse/strands-multi-agent-loop-bedrock-agentcore-iam-between-william-mclean-pqabc/).

## Siblings

- [strands-multi-agent-loop-bedrock-evals](https://github.com/xbill9/strands-multi-agent-loop-bedrock-evals): this loop scored with Strands Evals.
- [strands-multi-agent-loop-bedrock-telemetry](https://github.com/xbill9/strands-multi-agent-loop-bedrock-telemetry): this loop traced with Strands' OpenTelemetry support.

## Ports

`:8100`-`:8112` are the Gemma sibling's; this one uses `:8200`-`:8203` and `:8212` for the always-fail judge.
