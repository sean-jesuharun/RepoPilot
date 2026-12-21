FROM python:3.11-slim

# git: needed by the governance audit and patch generation. make: Makefile test discovery.
# Both are missing from python:3.11-slim (VERIFICATION_FINDINGS F1).
RUN apt-get update && \
    apt-get install -y --no-install-recommends git make && \
    rm -rf /var/lib/apt/lists/*

# Install common Python dev tools
RUN pip install --no-cache-dir ruff pytest

# Create unprivileged user
RUN useradd -m -u 1000 -s /bin/bash agent_user

# The scratchpad (.repopilot_tmp/) is created by SandboxManager.create() at runtime,
# after the repo is copied in (VERIFICATION_FINDINGS F2, F5).
WORKDIR /workspace

# Default to staying alive for exec commands
CMD ["sleep", "infinity"]
