FROM mcr.microsoft.com/playwright/python:v1.65.3-noble

COPY --from=ghcr.io/astral-sh/uv:0.11.28 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never
ENV PATH="/app/.venv/bin:$PATH"

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev

COPY stale_check stale_check
COPY web web
COPY --chown=1000:1000 data data

USER 1000
EXPOSE 7860
CMD ["uvicorn", "stale_check.app:app", "--host", "0.0.0.0", "--port", "7860"]
