# Artha Centralized Brain - application image (CPU only).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/models \
    TOKENIZERS_PARALLELISM=false

WORKDIR /app

# CPU-only PyTorch first: avoids pulling several GB of CUDA libraries.
RUN pip install --index-url https://download.pytorch.org/whl/cpu torch==2.15.0

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY artha_brain/ artha_brain/
COPY scripts/ scripts/
COPY tests/ tests/
COPY config/settings.yaml config/settings.yaml

# Non-root user; /models holds the downloaded embedding model (named volume).
RUN useradd --create-home --uid 1000 artha && mkdir -p /models && chown artha:artha /models
USER artha

# Phase 2: the container stays up so scripts can run inside it with `docker compose exec`.
# Phase 6 replaces this with the Streamlit server.
CMD ["sleep", "infinity"]
