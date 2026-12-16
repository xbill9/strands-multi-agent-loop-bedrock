# The multi-agent-loop course creator on Strands Agents, against Amazon Nova 2 Lite on Bedrock.
.PHONY: all help install local local-inproc down run run-inproc batch summary test test-fail test-fail-a2a lint format clean aws-agents aws-app aws-status aws-url aws-run aws-test-fail aws-batch aws-destroy

TOPIC ?= Curling
PORT_BASE ?= 8200
export PORT_BASE
PIP := python3 -m pip install --user --break-system-packages
TOPICS := "Curling" "History of coffee" "Create a course about the history of the bicycle" "Photosynthesis" "The Roman Empire"

all: help

help:
	@echo "make install       packages into the active python3 (no venv)"
	@echo "make local         three A2A agents ($$(($(PORT_BASE)+1))-$$(($(PORT_BASE)+3))) and the web app; UI at http://localhost:$(PORT_BASE)"
	@echo "make local-inproc  the web app with the agents in its own process (no A2A)"
	@echo "make down          stop the agents and the web app"
	@echo "make run [TOPIC=]  one run in the terminal, over A2A (needs make local)"
	@echo "make run-inproc    one run in the terminal, agents in process"
	@echo "make batch         five topics twice each over A2A into results/batch.jsonl (needs make local)"
	@echo "make summary       counts for results/batch.jsonl"
	@echo "make test          offline tests"
	@echo "make test-fail     fail path: a judge that always fails; loop stops after 3 rounds (in process)"
	@echo "make test-fail-a2a the same over A2A, with the stand-in judge on $$(($(PORT_BASE)+12))"
	@echo "make aws-agents    deploy the agents to Bedrock AgentCore Runtime (code zip, A2A, IAM auth)"
	@echo "make aws-app       build the web app in CodeBuild and run it on ECS Express Mode; prints the URL"
	@echo "make aws-status | aws-url"
	@echo "make aws-run [TOPIC=]  one run from here against the AgentCore agents, signed with SigV4"
	@echo "make aws-test-fail the fail path, against the always-fail judge on AgentCore"
	@echo "make aws-batch     the ten-run batch against AgentCore into results/aws-batch.jsonl"
	@echo "make aws-destroy   delete the ECS service and the runtimes"
	@echo "make lint | format | clean"
	@echo "Needs AWS credentials (aws login) with Bedrock access in us-east-1."

install:
	$(PIP) -r requirements.txt

local:
	infra/local.sh up

local-inproc:
	infra/local.sh up local

down:
	infra/local.sh down

run:
	cd agents && python3 orchestrator.py $(TOPIC)

run-inproc:
	cd agents && AGENTS=local python3 orchestrator.py $(TOPIC)

batch:
	python3 eval/run_batch.py results/batch.jsonl 2 $(TOPICS)

summary:
	python3 eval/summary.py results/batch.jsonl

test:
	python3 -m unittest discover -s tests -v

test-fail:
	cd agents && AGENTS=local FAIL_JUDGE=1 python3 orchestrator.py $(TOPIC)

test-fail-a2a:
	infra/local.sh up stub
	cd agents && JUDGE_URL=http://localhost:$$(($(PORT_BASE)+12))/ python3 orchestrator.py $(TOPIC)

AWS_ARNS = $(shell python3 -c "import json; d = json.load(open('.run/agentcore.json')); print(' '.join(k.upper() + '_ARN=' + v for k, v in d.items() if k != 'fail_judge'))" 2>/dev/null)
FAIL_JUDGE_ARN = $(shell python3 -c "import json; print(json.load(open('.run/agentcore.json'))['fail_judge'])" 2>/dev/null)

aws-agents:
	python3 infra/agentcore.py deploy

aws-app:
	infra/app.sh deploy

aws-status:
	python3 infra/agentcore.py status

aws-url:
	infra/app.sh url

aws-run:
	cd agents && env $(AWS_ARNS) python3 orchestrator.py $(TOPIC)

aws-test-fail:
	cd agents && env $(AWS_ARNS) JUDGE_ARN=$(FAIL_JUDGE_ARN) python3 orchestrator.py $(TOPIC)

aws-batch:
	env $(AWS_ARNS) python3 eval/run_batch.py results/aws-batch.jsonl 2 $(TOPICS)

aws-destroy:
	-infra/app.sh destroy
	python3 infra/agentcore.py destroy

lint:
	ruff check agents app eval tests infra
	ruff format --check agents app eval tests infra
	bash -n infra/local.sh
	bash -n infra/app.sh

format:
	ruff format agents app eval tests infra

clean:
	rm -rf .run agents/__pycache__ app/__pycache__ tests/__pycache__ eval/__pycache__ .ruff_cache
