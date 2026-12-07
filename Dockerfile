FROM python:3.12-slim AS build

COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /bin/uv

# Bytecode is compiled here: the app's user cannot write it, and each PDF starts a new process.
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# Dependencies first (spaCy model included): this layer only changes with the lock file.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-cache

COPY README.md ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable --no-cache


FROM python:3.12-slim

RUN useradd --system --no-create-home app
COPY --from=build /app/.venv /app/.venv

# uvicorn reads its host and port from these variables, and so does the `startup` log event.
ENV PATH="/app/.venv/bin:$PATH" UVICORN_HOST=0.0.0.0 UVICORN_PORT=8000

WORKDIR /app
USER app
EXPOSE 8000

# One worker: the limits per IP and per day live in its memory. No proxy headers: uvicorn must
# not replace the connection's IP with one written by the visitor.
CMD ["python", "-m", "uvicorn", "carta_clara.web.app:app", "--workers", "1", "--no-proxy-headers"]
