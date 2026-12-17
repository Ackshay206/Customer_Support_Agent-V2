# The API image: the same box runs on a laptop (compose.yaml), in CI and on a server.
# Python from ECR Public's copy of Docker's official image, so a build never waits on Docker Hub's limits.
FROM public.ecr.aws/docker/library/python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

# Dependencies before the code, so a code change doesn't reinstall them.
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app app
COPY policies policies

# Not root, so a bug in the app can't change the image's files.
RUN useradd --create-home --uid 10001 lumen
USER lumen

EXPOSE 8000
# One worker: the turn lock and the rate limits live in the process.
CMD ["uvicorn", "app.server:build", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
