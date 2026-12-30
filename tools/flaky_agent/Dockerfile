# The container that runs test code a model wrote (tools/flaky_agent/sandbox.py). Built from the
# locked dependencies before anything has changed the checkout; the checkout itself is mounted
# read-only at /repo. From the repo root: docker build -f tools/flaky_agent/Dockerfile .
# The browsers in the base image fit one Playwright version, the one in uv.lock
# (tests/infra_tests/test_flaky_agent_sandbox.py checks it).
FROM mcr.microsoft.com/playwright/python:v1.66.1-noble
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY contracts ./contracts
COPY services ./services
RUN uv sync --frozen --group e2e --no-editable --python /usr/bin/python3 \
  && rm -rf contracts services /root/.cache
COPY tools/flaky_agent/forward.py /opt/forward.py
RUN useradd --no-create-home --uid 10001 tests \
  && mkdir /results && chown tests /results
ENV PATH="/app/.venv/bin:$PATH" HOME=/tmp PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER tests
WORKDIR /repo
ENTRYPOINT ["/usr/bin/python3", "-I", "/opt/forward.py"]
