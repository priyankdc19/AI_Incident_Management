# Fault controller image. Build from the repository root: docker build -f services/fault_controller/Dockerfile .
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first, so a code change does not reinstall them. The controller uses the demo app's
# table definitions and the shared action catalog, so those packages are installed.
COPY pyproject.toml uv.lock .python-version ./
COPY services/catalog/pyproject.toml services/catalog/
COPY services/demo_app/pyproject.toml services/demo_app/
COPY services/fault_controller/pyproject.toml services/fault_controller/
COPY services/incidentpilot/pyproject.toml services/incidentpilot/
COPY services/mcp_servers/pyproject.toml services/mcp_servers/
RUN uv sync --frozen --no-dev --package fault-controller --no-install-workspace

COPY services/catalog/src services/catalog/src
COPY services/demo_app/src services/demo_app/src
COPY services/fault_controller/src services/fault_controller/src
RUN uv sync --frozen --no-dev --package fault-controller --no-editable

RUN useradd --create-home --uid 10002 controller
USER controller

ENTRYPOINT ["python", "-m", "fault_controller"]
