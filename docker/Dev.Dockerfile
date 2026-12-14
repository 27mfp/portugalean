# Development image for portugalean (Python, Lean 4 via elan, and Node.js 22 LTS).
# The repository is mounted at run time, so only the toolchain is installed here.
ARG PYTHON_VERSION=3.12
FROM node:22-bookworm-slim AS node_bin
FROM python:${PYTHON_VERSION}-slim-bookworm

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
    && git config --system --add safe.directory /usr/src/app

COPY --from=node_bin /usr/local/bin/node /usr/local/bin/node

COPY lean-toolchain /tmp/lean-toolchain
RUN curl -sSfL -o /tmp/elan-init.sh https://raw.githubusercontent.com/leanprover/elan/master/elan-init.sh \
    && sh /tmp/elan-init.sh -y --no-modify-path --default-toolchain none \
    && toolchain="$(tr -d '\r\n' < /tmp/lean-toolchain)" \
    && elan toolchain install "${toolchain}" \
    && elan default "${toolchain}" \
    && rm -f /tmp/elan-init.sh /tmp/lean-toolchain \
    && chmod -R a+rX "${ELAN_HOME}" \
    && lake --version \
    && node --version

WORKDIR /usr/src/app

# Keeps the container running. Commands run via `docker exec` or `container exec` (see Makefile).
CMD ["sleep", "infinity"]
