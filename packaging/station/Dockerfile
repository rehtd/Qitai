FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 QITAI_STATION_DATA=/data
WORKDIR /srv/qitai
RUN python -m pip install --no-cache-dir "aiohttp>=3.12,<4" "cryptography>=42" \
    && groupadd --gid 10001 qitai \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin qitai \
    && install -d -m 0700 -o 10001 -g 10001 /data
COPY share_station.py ./
COPY sharing/__init__.py sharing/protocol.py sharing/origins.py sharing/store.py sharing/delivery.py sharing/station.py ./sharing/
COPY sharing/assets/index.html sharing/assets/gate.css sharing/assets/gate.js ./sharing/assets/
USER 10001:10001
EXPOSE 9686
ENTRYPOINT ["python", "-B", "-u", "share_station.py"]
CMD ["--help"]
