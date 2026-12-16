# Web app for ECS Express Mode: the FastAPI frontend and the Strands graph, calling the agents on AgentCore Runtime.
FROM public.ecr.aws/docker/library/python:3.14-slim
RUN pip install --no-cache-dir 'strands-agents[a2a]>=1.70.0' 'a2a-sdk>=0.3.26,<0.4' boto3 fastapi httpx uvicorn
WORKDIR /srv
COPY agents agents
COPY app app
ENV HOST=0.0.0.0 PORT=8080 PYTHONUNBUFFERED=1
WORKDIR /srv/app
EXPOSE 8080
CMD ["python3", "main.py"]
