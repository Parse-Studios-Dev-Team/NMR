# MiniLM embedder (TEI-compatible /embed). The lab mounts a snapshot. Otherwise the model downloads on first use.
FROM python:3.11-slim
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
 && pip install --no-cache-dir "sentence-transformers>=3.0" fastapi "uvicorn[standard]"
COPY server.py /app/server.py
WORKDIR /app
USER nobody
ENV HOME=/tmp
EXPOSE 80
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "80"]
