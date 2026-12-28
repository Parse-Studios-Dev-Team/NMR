FROM python:3.12-slim

ARG NMR_GIT_SHA=
ARG NMR_GIT_COMMITTED_AT=
ENV NMR_GIT_SHA=$NMR_GIT_SHA
ENV NMR_GIT_COMMITTED_AT=$NMR_GIT_COMMITTED_AT

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN useradd -m appuser && chown -R appuser:appuser /app
COPY entrypoint.sh /entrypoint.sh
RUN chmod 0755 /entrypoint.sh
USER root

EXPOSE 8000
ENTRYPOINT ["/entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
