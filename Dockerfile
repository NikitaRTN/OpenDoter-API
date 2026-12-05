# OpenDoter API server with the Python replay parser (default).
# No Java, Maven or Node.js is needed. The legacy Java parser image is in Dockerfile.java-legacy.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OPENDOTER_PARSER=python \
    PORT=8080

WORKDIR /app
COPY requirements.txt python_parser/requirements.txt /tmp/req/
RUN pip install --no-cache-dir -r /tmp/req/requirements.txt \
 && pip install --no-cache-dir -r /tmp/req/python_parser/requirements.txt \
 && rm -rf /tmp/req

COPY server.py constants_*.json ./
COPY server_modules ./server_modules
COPY python_parser ./python_parser

EXPOSE 8080
CMD ["python", "server.py"]
