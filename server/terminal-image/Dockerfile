# Imagem do sandbox do terminal no servidor (docs/server-terminal.md).
# Mínima de propósito: shell, git, curl, jq, python. Sem compiladores, sem
# sudo, sem docker. O contêiner roda como usuário não-root, rootfs somente
# leitura, e só /workspace é gravável (ver terminal_sandbox.run_args).
FROM python:3.12-slim-bookworm

RUN apt-get update \
 && apt-get install -y --no-install-recommends git curl jq ca-certificates procps \
 && rm -rf /var/lib/apt/lists/* \
 && python -m pip install --no-cache-dir --upgrade pip

ENV LANG=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /workspace
CMD ["sleep", "infinity"]
