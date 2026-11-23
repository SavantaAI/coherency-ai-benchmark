# T3 Code plus the Codex CLI, and no other harness.
# T3's codex provider (setup mode "existing") runs `codex app-server` from
# PATH with CODEX_HOME at ~/.codex. The login is a placeholder auth.json the
# environment copies in before the first start; the gateway holds the real
# one.
ARG BASE_IMAGE=t3-harness-base:dev
FROM ${BASE_IMAGE}

ARG CODEX_VERSION=0.171.0

USER root
# The launcher (bin/codex.js) finds the platform binary in its optional
# dependency at run time, so no install script is needed.
RUN npm install -g --ignore-scripts "@openai/codex@${CODEX_VERSION}" \
 && npm cache clean --force \
 && rm -rf /root/.npm
COPY codex/settings.json /etc/t3-settings.json
COPY codex/config.toml /etc/codex/config.toml
USER node
RUN mkdir -p /home/node/.codex \
 && codex --version
