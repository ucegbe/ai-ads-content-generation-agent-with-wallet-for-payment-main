# ============================================================================
# Stage 1: Builder Stage
# ============================================================================
FROM ghcr.io/astral-sh/uv:python3.11-bookworm-slim AS builder

WORKDIR /build

# Install ALL build dependencies required for Python packages
# Including make, gcc, g++, and other common build tools
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    g++ \
    make \
    cmake \
    libffi-dev \
    libssl-dev \
    python3-dev \
    build-essential \
    libsodium-dev \
    libsodium23 \
    python3-pip \
    && rm -rf /var/lib/apt/lists/*

# Copy dependency files
COPY pyproject.toml uv.lock* ./

# Let uv sync create and manage the virtual environment automatically
# By default, it creates .venv in the current directory
RUN uv sync --no-dev --prerelease=allow

# Reinstall BCL using pip to fix missing _sodium module
RUN echo "=== REINSTALLING BCL WITH SYSTEM PIP ===" && \
    pip cache purge && \
    pip uninstall -y bcl --break-system-packages 2>/dev/null || true && \
    pip install --no-cache-dir --force-reinstall --upgrade --target=/build/.venv/lib/python3.11/site-packages bcl && \
    echo "=== BCL REINSTALL COMPLETE ==="

# ============================================================================
# Stage 2: Runtime Stage
# ============================================================================
FROM python:3.11-slim

LABEL maintainer="Your Name <your.email@example.com>"
LABEL description="FastAPI Agent for AWS Bedrock AgentCore Runtime"
LABEL version="1.0.0"

WORKDIR /app

# Install only runtime dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Copy virtual environment from builder
COPY --from=builder /build/.venv /app/.venv

RUN /app/.venv/bin/python -c "import bcl; print(f'BCL imported')"
RUN /app/.venv/bin/python -c "import coinbase_agentkit ; print(f'Successfully imported coinbase_agentkit')"

# Copy application code
COPY agent.py .

# Environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8080 \
    HOST=0.0.0.0 \
    AWS_REGION=us-east-1 \
    PATH="/app/.venv/bin:${PATH}" \
    VIRTUAL_ENV="/app/.venv"

# Create non-root user
RUN useradd -m -u 1000 bedrock_agentcore
USER bedrock_agentcore

HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:8080/ping || exit 1

EXPOSE 8080

CMD ["python", "-m", "uvicorn", "agent:app", "--host", "0.0.0.0", "--port", "8080", "--log-level", "info", "--loop", "asyncio"]