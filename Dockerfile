FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

RUN groupadd --gid 1000 fea \
    && useradd --uid 1000 --gid 1000 --create-home --shell /usr/sbin/nologin fea \
    && mkdir -p /data \
    && chown -R fea:fea /data

COPY requirements.txt ./
RUN pip install -r requirements.txt

COPY --chown=fea:fea fea ./fea
COPY --chown=fea:fea claims.example.yml config.example.yml ./
COPY --chmod=755 docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

# Внутри контейнера слушаем все интерфейсы; данные и ключ — в /data (volume).
ENV FEA_LISTEN_ADDR=0.0.0.0:8088 \
    FEA_DB_PATH=/data/fea.db \
    FEA_ENCRYPTION_KEY_FILE=/data/cookie.key

VOLUME ["/data"]
EXPOSE 8088

USER fea

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8088/api/v1/healthz', timeout=3).status == 200 else 1)"

ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["serve"]
