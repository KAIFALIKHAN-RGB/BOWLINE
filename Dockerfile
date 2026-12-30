# Stage 1: build the React frontend.
FROM node:24-slim AS frontend-build
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: serve the API and the built frontend from one container.
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    CODEBASE_PUBLIC_MODE=true \
    CODEBASE_EMBEDDING_BACKEND=onnx \
    PORT=7860

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# The folder name becomes the indexed demo repository name.
WORKDIR /app/BOWLINE

COPY requirements-deploy.txt ./
RUN python -m pip install --upgrade pip && python -m pip install -r requirements-deploy.txt

COPY . .
COPY --from=frontend-build /app/frontend/dist ./frontend/dist

# Preload this project so visitors can ask about it right away.
# Keep imported sources and runtime data outside the BOWLINE source tree.
WORKDIR /app
ENV PYTHONPATH=/app/BOWLINE \
    CODEBASE_ALLOWED_REPOSITORY_ROOTS=/app/data/imported_repositories
RUN python BOWLINE/scripts/build_demo_index.py

EXPOSE 7860
CMD ["python", "-m", "src.api.server"]
