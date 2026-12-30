FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 MPLBACKEND=Agg

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install ".[postgres,langfuse]"

COPY benchmarks ./benchmarks
COPY cassettes ./cassettes
COPY scripts ./scripts
COPY docker/entrypoint.sh /entrypoint.sh

# run as an unprivileged user: the Python sandbox inherits these restrictions
RUN useradd --create-home --uid 10001 ads && mkdir -p data runs && chown -R ads:ads /app && chmod +x /entrypoint.sh
USER ads

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"
ENTRYPOINT ["/entrypoint.sh"]
CMD ["ads", "serve", "--host", "0.0.0.0", "--port", "8000"]
