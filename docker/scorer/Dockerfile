# The official SWE-bench evaluation harness, run in Linux.
#
# On the development machine the harness can't run on the Windows host: an Application
# Control policy blocks the DLLs of its dependencies (pandas). In this container it runs
# fine and drives the host's Docker through the mounted socket.
#
# Build:  docker build -t repopilot-swebench-scorer:5.0.2 docker/scorer
FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir "swebench==5.0.2"
WORKDIR /work
