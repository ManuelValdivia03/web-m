FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends openssl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --create-home webm \
    && install -d -m 0700 -o webm -g webm /data /data/private
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY webm ./webm
USER webm
CMD ["uvicorn","webm.app:create_app","--factory","--host","0.0.0.0","--port","8000","--forwarded-allow-ips","172.30.225.2","--no-access-log"]
