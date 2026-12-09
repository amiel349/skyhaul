FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
# Build the venv at the same path it runs from: venv scripts hard-code their interpreter path.
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
COPY contracts/pyproject.toml ./contracts/pyproject.toml
COPY contracts/src ./contracts/src
COPY services/copilot ./services/copilot
RUN uv sync --frozen --no-dev --package skyhaul-copilot --no-editable

FROM python:3.12-slim
RUN useradd --create-home --uid 10001 app
COPY --from=build /app/.venv /app/.venv
WORKDIR /app
COPY contracts/copilot ./contracts/copilot
# The demo area bounds a clicked map point (ADR 0025).
COPY contracts/geo ./contracts/geo
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER app
EXPOSE 8001
HEALTHCHECK --interval=5s --timeout=5s --retries=5 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/readyz', timeout=4)"]
CMD ["gunicorn", "--bind", "0.0.0.0:8001", "--workers", "1", "--threads", "8", "skyhaul_copilot:create_app()"]
