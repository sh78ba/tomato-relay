FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt ./
RUN sed '/^# Development only/,$d' requirements.txt | python -m pip install --no-cache-dir -r /dev/stdin
ENV PYTHONDONTWRITEBYTECODE=1
COPY app app
COPY web web
COPY migrations migrations
COPY alembic.ini .
USER 10001
CMD ["sh","-c","alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --no-access-log"]
