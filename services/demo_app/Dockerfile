# One image for the demo API, worker, FX stub and database setup.
# Build from the repository root: docker build -f services/demo_app/Dockerfile .
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first, so a code change does not reinstall them. uv needs every workspace member's
# pyproject.toml to read the lockfile, but only the demo app's code.
COPY pyproject.toml uv.lock .python-version ./
COPY services/catalog/pyproject.toml services/catalog/
COPY services/demo_app/pyproject.toml services/demo_app/
COPY services/fault_controller/pyproject.toml services/fault_controller/
COPY services/incidentpilot/pyproject.toml services/incidentpilot/
COPY services/mcp_servers/pyproject.toml services/mcp_servers/
RUN uv sync --frozen --no-dev --package demo-app --no-install-workspace

COPY services/demo_app/src services/demo_app/src
RUN uv sync --frozen --no-dev --package demo-app --no-editable

RUN useradd --create-home --uid 10001 app && mkdir -p /var/log/demo && chown app /var/log/demo
USER app

ENTRYPOINT ["python", "-m", "demo_app"]
