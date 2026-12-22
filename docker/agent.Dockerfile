# Agent sandbox: a plain shell with scientific Python for scratch calculations.
# It contains no simulator binary, no secrets, no oracle files and no seeds.
# CI (job `agent-image-scan`) fails if any of those appear.
FROM python:3.12-slim-bookworm
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl jq ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir numpy==2.* scipy==1.* \
 && useradd --create-home --uid 10003 agent
COPY --chmod=755 docker/kitchen-cli.sh /usr/local/bin/kitchen
USER agent
WORKDIR /home/agent
CMD ["sleep", "infinity"]
