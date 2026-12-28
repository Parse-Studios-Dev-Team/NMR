FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY src ./src
COPY accountant ./accountant
ENV PYTHONPATH=/app/src
# Local household reads are the owner stdio launcher only. This image ignores
# NMR_LOCAL_READ. NMR_MCP_RUNTIME is what the process checks.
ENV NMR_MCP_RUNTIME=docker
ENV NMR_LOCAL_READ=""
ENV NMR_MCP_TRANSPORT=""
ENV NMR_LOCAL_READ_ENTRY=""
CMD ["python", "src/server.py"]
