"""Deploy the agents to Amazon Bedrock AgentCore Runtime, one A2A runtime each, from a code zip.

    python3 infra/agentcore.py deploy    package, upload, create or update the runtimes, wait for READY
    python3 infra/agentcore.py status    runtime names, status and ARNs
    python3 infra/agentcore.py destroy   delete the runtimes (the bucket and role stay)

No container: AgentCore direct code deployment runs `<agent>.py` on Python 3.14, arm64, from a zip of
this repo's agents/ plus their dependencies as aarch64 wheels. Inbound auth is IAM (SigV4), the default
when no authorizer is configured. The ARNs go to .run/agentcore.json for `make run-aws` and the web app.
"""

import json
import os
import shutil
import subprocess
import sys
import time
import zipfile

import boto3

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REGION = os.environ.get("AWS_REGION", "us-east-1")
MODEL_ID = os.environ.get("MODEL_ID", "us.amazon.nova-2-lite-v1:0")
PREFIX = "strands_loop_"
# runtime suffix -> entry script; fail_judge is the always-fail stand-in for the fail path.
AGENTS = {
    "researcher": "researcher.py",
    "judge": "judge.py",
    "content_builder": "content_builder.py",
    "fail_judge": "fail_judge.py",
}
ROLE = "strands-loop-agentcore-exec"
STATE = os.path.join(ROOT, ".run", "agentcore.json")
BUILD = os.path.join(ROOT, ".run", "agentcore-build")
DEPS = [
    "strands-agents[a2a]==1.70.0",
    "a2a-sdk[http-server]==0.3.26",
    "boto3",
    "botocore[crt]",
    "httpx",
    "uvicorn",
]

sts = boto3.client("sts", region_name=REGION)
ACCOUNT = sts.get_caller_identity()["Account"]
BUCKET = f"strands-loop-agentcore-{ACCOUNT}-{REGION}"
ctl = boto3.client("bedrock-agentcore-control", region_name=REGION)
iam = boto3.client("iam")
s3 = boto3.client("s3", region_name=REGION)


def package() -> str:
    """agents/*.py and tests/fail_judge.py at the zip root, deps as aarch64 cp314 wheels. Returns the zip path."""
    pkg = os.path.join(BUILD, "pkg")
    shutil.rmtree(BUILD, ignore_errors=True)
    os.makedirs(pkg)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--quiet",
            "--break-system-packages",
            "--no-warn-conflicts",
            "--target",
            pkg,
            "--platform",
            "manylinux2014_aarch64",
            "--platform",
            "manylinux_2_28_aarch64",
            "--implementation",
            "cp",
            "--python-version",
            "3.14",
            "--only-binary=:all:",
            *DEPS,
        ],
        check=True,
    )
    for f in os.listdir(os.path.join(ROOT, "agents")):
        if f.endswith(".py"):
            shutil.copy(os.path.join(ROOT, "agents", f), pkg)
    shutil.copy(os.path.join(ROOT, "tests", "fail_judge.py"), pkg)
    out = os.path.join(BUILD, "agents.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for d, dirs, files in os.walk(pkg):
            dirs[:] = [x for x in dirs if x != "__pycache__"]
            for f in files:
                path = os.path.join(d, f)
                info = zipfile.ZipInfo.from_file(path, os.path.relpath(path, pkg))
                info.external_attr = 0o644 << 16  # docs: files 644, directories 755
                info.compress_type = zipfile.ZIP_DEFLATED
                with open(path, "rb") as fh:
                    z.writestr(info, fh.read())
    print(f"package {out}: {os.path.getsize(out) / 1e6:.1f} MB")
    return out


def bucket() -> None:
    try:
        s3.head_bucket(Bucket=BUCKET)
    except s3.exceptions.ClientError:
        s3.create_bucket(Bucket=BUCKET)
        s3.put_public_access_block(
            Bucket=BUCKET,
            PublicAccessBlockConfiguration={
                k: True
                for k in (
                    "BlockPublicAcls",
                    "IgnorePublicAcls",
                    "BlockPublicPolicy",
                    "RestrictPublicBuckets",
                )
            },
        )


def role() -> str:
    """Execution role: Nova 2 Lite through its US inference profile, logs, the code zip, nothing else."""
    trust = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": "bedrock-agentcore.amazonaws.com"},
                "Action": "sts:AssumeRole",
                "Condition": {"StringEquals": {"aws:SourceAccount": ACCOUNT}},
            }
        ],
    }
    base_model = MODEL_ID.split(".", 1)[
        1
    ]  # us.amazon.nova-2-lite-v1:0 -> amazon.nova-2-lite-v1:0
    policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": [
                    "bedrock:InvokeModel",
                    "bedrock:InvokeModelWithResponseStream",
                ],
                "Resource": [
                    f"arn:aws:bedrock:*::foundation-model/{base_model}",
                    f"arn:aws:bedrock:{REGION}:{ACCOUNT}:inference-profile/{MODEL_ID}",
                ],
            },
            {
                "Effect": "Allow",
                "Action": [
                    "logs:CreateLogGroup",
                    "logs:CreateLogStream",
                    "logs:PutLogEvents",
                    "logs:DescribeLogStreams",
                    "logs:DescribeLogGroups",
                ],
                "Resource": f"arn:aws:logs:{REGION}:{ACCOUNT}:*",
            },
            {
                "Effect": "Allow",
                "Action": ["s3:GetObject"],
                "Resource": f"arn:aws:s3:::{BUCKET}/*",
            },
        ],
    }
    try:
        arn = iam.get_role(RoleName=ROLE)["Role"]["Arn"]
    except iam.exceptions.NoSuchEntityException:
        arn = iam.create_role(
            RoleName=ROLE, AssumeRolePolicyDocument=json.dumps(trust)
        )["Role"]["Arn"]
        time.sleep(10)  # IAM propagation before AgentCore assumes it
    iam.put_role_policy(
        RoleName=ROLE, PolicyName="runtime", PolicyDocument=json.dumps(policy)
    )
    return arn


def runtimes() -> dict:
    out, token = {}, None
    while True:
        page = ctl.list_agent_runtimes(**({"nextToken": token} if token else {}))
        for r in page["agentRuntimes"]:
            if r["agentRuntimeName"].startswith(PREFIX):
                out[r["agentRuntimeName"][len(PREFIX) :]] = r
        token = page.get("nextToken")
        if not token:
            return out


def wait_ready(rid: str) -> dict:
    for _ in range(120):
        r = ctl.get_agent_runtime(agentRuntimeId=rid)
        if r["status"] in ("READY", "CREATE_FAILED", "UPDATE_FAILED"):
            return r
        time.sleep(5)
    raise TimeoutError(rid)


def url_of(arn: str) -> str:
    sys.path.insert(0, os.path.join(ROOT, "agents"))
    from agentcore import runtime_url

    return runtime_url(arn)


def deploy() -> None:
    zip_path = package()
    bucket()
    key = f"agents/{int(time.time())}.zip"
    s3.upload_file(zip_path, BUCKET, key)
    role_arn = role()
    have = runtimes()
    state = {}
    for name, entry in AGENTS.items():
        env = {
            "HOST": "0.0.0.0",
            "AGENT_PORT": "9000",
            "MODEL_ID": MODEL_ID,
            "AWS_REGION": REGION,
        }
        if name in have:
            env["PUBLIC_URL"] = url_of(have[name]["agentRuntimeArn"])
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
        if name in have:
            rid = have[name]["agentRuntimeId"]
            ctl.update_agent_runtime(agentRuntimeId=rid, **spec)
        else:
            created = ctl.create_agent_runtime(agentRuntimeName=PREFIX + name, **spec)
            rid = created["agentRuntimeId"]
            # The card must advertise the runtime URL, known only once the ARN exists.
            wait_ready(rid)
            env["PUBLIC_URL"] = url_of(created["agentRuntimeArn"])
            ctl.update_agent_runtime(agentRuntimeId=rid, **spec)
        r = wait_ready(rid)
        print(f"{name:16s} {r['status']:12s} version {r['agentRuntimeVersion']}")
        if r["status"] != "READY":
            sys.exit(f"{name}: {r.get('failureReason', r['status'])}")
        state[name] = r["agentRuntimeArn"]
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    with open(STATE, "w") as f:
        json.dump(state, f, indent=1)
    print(f"ARNs in {STATE}")


def status() -> None:
    for name, r in runtimes().items():
        print(f"{name:16s} {r['status']:12s} {r['agentRuntimeArn']}")


def destroy() -> None:
    for name, r in runtimes().items():
        ctl.delete_agent_runtime(agentRuntimeId=r["agentRuntimeId"])
        print(f"deleted {name}")
    if os.path.exists(STATE):
        os.remove(STATE)


if __name__ == "__main__":
    {"deploy": deploy, "status": status, "destroy": destroy}[
        sys.argv[1] if len(sys.argv) > 1 else "status"
    ]()
