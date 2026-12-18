FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY server.py ./
COPY server_modules ./server_modules
COPY python_parser ./python_parser
COPY constants_*.json ./

ENV PORT=8080
EXPOSE 8080
CMD ["python", "server.py"]
