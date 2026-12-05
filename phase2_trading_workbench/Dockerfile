FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    QUANTLAB_API_HOST=0.0.0.0 \
    QUANTLAB_DATABASE=/data/quantlab_phase2.db \
    QUANTLAB_LOG_PATH=/data/logs/quantlab.log

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir .

VOLUME ["/data"]
EXPOSE 8000 8501
CMD ["python", "-m", "trading_workbench.persistent_demo", "--serve"]
