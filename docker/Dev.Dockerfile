# Development image for portugalean (Python, Lean 4 via elan, and Node.js 22 LTS).
# The repository is mounted at run time, so only the toolchain is installed here.
ARG PYTHON_VERSION=3.12
ARG ELAN_VERSION=v4.5.0
FROM node:22-bookworm-slim AS node_bin
FROM python:${PYTHON_VERSION}-slim-bookworm

ARG ELAN_VERSION

ENV DEBIAN_FRONTEND=noninteractive \
    ELAN_HOME=/usr/local/elan \
    PATH="/usr/local/elan/bin:${PATH}" \
    USE_CONTAINER=0

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        git \
        libatomic1 \
        libstdc++6 \
        make \
        rsync \
        sqlite3 \
        xz-utils \
        zstd \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 1000 dev \
    && useradd --uid 1000 --gid 1000 --create-home --home-dir /home/dev --shell /bin/bash dev \
    && chmod 1777 /home/dev \
    && mkdir -p /usr/src/app \
    && chown dev:dev /usr/src/app \
    && git config --system --add safe.directory /usr/src/app

COPY --from=node_bin /usr/local/bin/node /usr/local/bin/node

COPY lean-toolchain /tmp/lean-toolchain
RUN arch="$(uname -m)" \
    && case "${arch}" in \
        x86_64|aarch64) ;; \
        *) echo "Unsupported architecture: ${arch}" >&2; exit 1 ;; \
       esac \
    && curl -sSfL -o /tmp/elan.tar.gz \
        "https://github.com/leanprover/elan/releases/download/${ELAN_VERSION}/elan-${arch}-unknown-linux-gnu.tar.gz" \
    && tar -xzf /tmp/elan.tar.gz -C /tmp \
    && /tmp/elan-init -y --no-modify-path --default-toolchain none \
    && toolchain="$(tr -d '\r\n' < /tmp/lean-toolchain)" \
    && elan toolchain install "${toolchain}" \
    && elan default "${toolchain}" \
    && rm -f /tmp/elan.tar.gz /tmp/elan-init /tmp/lean-toolchain \
    && chmod -R a+rX "${ELAN_HOME}" \
    && lake --version \
    && node --version

ENV HOME=/home/dev
USER dev
WORKDIR /usr/src/app

# Keeps the container running. Commands run via `docker exec` or `container exec` (see Makefile).
CMD ["sleep", "infinity"]
