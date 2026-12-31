FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /opt/engine
COPY pyproject.toml requirements*.txt ./
COPY iac_agent/ ./iac_agent/
RUN useradd --uid 10001 --create-home magi && mkdir /data && chown magi:magi /data
EXPOSE 8000
CMD ["python", "-m", "iac_agent", "--host", "0.0.0.0", "--port", "8000", "--db", "/data/engine.sqlite"]

FROM runtime AS staging
ARG RDS_CA_SHA256
RUN --mount=type=secret,id=rds_ca,required=true \
    echo "$RDS_CA_SHA256  /run/secrets/rds_ca" | sha256sum --check - && \
    install -m 0444 /run/secrets/rds_ca /etc/ssl/certs/magi-rds.pem
RUN pip install --no-cache-dir '.[sagemaker,postgres]' -c requirements-costs.txt
USER magi

FROM runtime AS local
RUN pip install --no-cache-dir --progress-bar off --timeout 60 --retries 5 '.[deploy,postgres]' -r requirements-costs.txt -r requirements-mcp.txt -r requirements-langfuse.txt -r requirements-langgraph.txt -r requirements-observability.txt
USER magi
