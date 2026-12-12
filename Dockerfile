# Optional single-container image (Hugging Face Docker Space or any Docker host).
# The recommended free deployment is Render (native Python, no Docker) + Vercel: see RENDER_VERCEL_DEPLOYMENT.md.
# Builds the React frontend, then serves it and the FastAPI backend together on port 7860.
# Embeddings come from the configured API (EMBEDDING_PROVIDER, default Gemini), so no model is baked in.

FROM node:22-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build


FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
COPY requirements.txt /tmp/requirements.txt
RUN uv pip install --system --no-cache -r /tmp/requirements.txt

# Hugging Face runs the container as user ID 1000, so the app folder must belong to that user.
RUN useradd -m -u 1000 user \
    && mkdir -p /home/user/app/runtime \
    && chown -R user:user /home/user/app
USER user
ENV HOME=/home/user \
    PYTHONUNBUFFERED=1 \
    OPENBLAS_NUM_THREADS=1 \
    OMP_NUM_THREADS=1 \
    MKL_NUM_THREADS=1
WORKDIR /home/user/app

COPY --chown=user backend ./backend
COPY --chown=user datasets ./datasets
COPY --chown=user --from=frontend /build/dist ./frontend/dist

EXPOSE 7860
# Exactly one worker: the run supervisor and live-update counter live in this process.
CMD ["python", "-m", "uvicorn", "backend.api:app", "--host", "0.0.0.0", "--port", "7860", "--workers", "1", "--no-access-log", "--timeout-graceful-shutdown", "15"]
