FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    STORAGE_DIR=/tmp/tabshift \
    PORT=8000

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# 루트가 아닌 사용자로 실행
RUN useradd --create-home appuser
USER appuser

EXPOSE 8000
# Render/Fly.io/Railway가 넘겨주는 PORT를 따른다. 앞단 프록시가 알려 주는 실제 접속자 IP로 요청 수를 제한한다
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
