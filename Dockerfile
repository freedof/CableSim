ARG CORE_IMAGE=workbench-0
FROM python:3.13-slim-bookworm@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7 AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

FROM base AS solver
RUN apt-get update && apt-get install -y --no-install-recommends cmake g++ make
COPY work/dynamics_solver_cpp/ src/
RUN cmake -S src -B /build -DCMAKE_BUILD_TYPE=Release && \
    cmake --build /build --target dynamics_solver_run_case --parallel 3

FROM node:22-bookworm-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e AS node
FROM node AS assets
WORKDIR /app/tools/dynamics_solver_web_viewer
COPY tools/dynamics_solver_web_viewer/package*.json ./
RUN npm ci --no-audit --no-fund
COPY LICENSE NOTICE THIRD_PARTY_NOTICES.txt /app/
COPY tools/dynamics_solver_web_viewer/ ./
RUN npm run build

FROM base AS workbench-0
RUN apt-get update && apt-get install -y --no-install-recommends libstdc++6 && rm -rf /var/lib/apt/lists/*
COPY tools/dynamics_solver_backend/requirements-mysql.txt tools/dynamics_solver_backend/
COPY tools/dynamics_solver_agent/requirements-protocol.txt tools/dynamics_solver_agent/
COPY tools/dynamics_solver_assistant/requirements.txt tools/dynamics_solver_assistant/
RUN pip install --no-cache-dir -r tools/dynamics_solver_assistant/requirements.txt \
    -r tools/dynamics_solver_agent/requirements-protocol.txt && pip check
COPY --from=assets /usr/local/bin/node /usr/local/bin/node
COPY --from=assets /app/tools/dynamics_solver_web_viewer/vendor.bundle.js tools/dynamics_solver_web_viewer/
COPY --from=solver /build/dynamics_solver_run_case /usr/local/bin/
COPY LICENSE NOTICE THIRD_PARTY_NOTICES.txt README*.md ./
COPY tools/ tools/
COPY docs/ docs/
COPY examples/ examples/
COPY work/dynamics_solver_cpp/cases/ work/dynamics_solver_cpp/cases/
COPY setup_cablesim.py ./
ENV HOME=/tmp/home CABLESIM_CONTAINER=1 WORKBENCH_SOLVER_EXE=/usr/local/bin/dynamics_solver_run_case \
    WORKBENCH_OPENCODE_EXE=/usr/local/bin/opencode CABLESIM_HOME=/state WORKBENCH_ASSISTANT_BUNDLE_DIR=/opt/assistant
# A private ZIP extraction may leave root-owned 0600 files and 0700 directories.
# Normalize only the public application tree, never the data or credential mounts.
RUN find /app -type d -exec chmod 0755 {} + && \
    find /app -type f -exec chmod 0644 {} + && \
    node --version && \
    install -d -o 10001 -g 10001 -m 700 /state /keys/install /keys/runtime && \
    install -d -o 10001 -g 10001 -m 755 /keys/mysql
USER 10001:10001
RUN test -r /app/setup_cablesim.py && test -r /app/tools/dynamics_solver_web_viewer/vendor.bundle.js
LABEL freedof.cablesim.assistant="0"
ENTRYPOINT ["python", "/app/setup_cablesim.py"]

FROM node AS assistant
RUN npm install --prefix /assistant --ignore-scripts --no-audit --no-fund opencode-linux-x64@1.19.6

FROM base AS plugin
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
COPY tools/dynamics_solver_assistant/plugin/ plugin/
COPY tools/dynamics_solver_assistant/plugin_bundle.py ./
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm && \
    WORKBENCH_ASSISTANT_BUNDLE_DIR=/opt/assistant python plugin_bundle.py install

# The manager extends the installed image, never an unverified replacement of the application.
FROM ${CORE_IMAGE} AS workbench-1
COPY --from=assistant /assistant/node_modules/opencode-linux-x64/bin/opencode /usr/local/bin/opencode
COPY --from=plugin /opt/assistant/ /opt/assistant/
RUN python tools/dynamics_solver_assistant/plugin_bundle.py check && \
    python -c "import hashlib; from tools.dynamics_solver_assistant.local import EXE,SHA256; assert hashlib.sha256(EXE.read_bytes()).hexdigest()==SHA256"
LABEL freedof.cablesim.assistant="1"
