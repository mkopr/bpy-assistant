FROM ghcr.io/astral-sh/uv:latest AS uv

FROM python:3.13-slim

COPY --from=uv /uv /usr/local/bin/uv

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --no-dev --frozen

ENV PATH="/app/.venv/bin:$PATH"

COPY app/ ./app/
COPY scripts/_bpy_execute_inner.py \
     scripts/_bpy_get_scene_state_inner.py \
     scripts/_bpy_introspect_api_inner.py \
     ./scripts/

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
