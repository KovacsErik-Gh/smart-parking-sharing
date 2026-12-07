# O singură imagine Python pentru toate nodurile; comanda se alege în docker-compose.yml
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 LOG_FORMAT=json
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY common.py ./
COPY backend ./backend
COPY simulator ./simulator
COPY dashboard ./dashboard
COPY ml ./ml
RUN python -m ml.train --model-only
