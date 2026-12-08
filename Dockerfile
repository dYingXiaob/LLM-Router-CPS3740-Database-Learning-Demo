FROM python:3.13-slim AS builder
WORKDIR /build
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential pkg-config default-libmysqlclient-dev \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt ./
RUN pip wheel --no-cache-dir --wheel-dir /wheels -r requirements.txt

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends libmariadb3 gettext \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --user-group router
COPY --from=builder /wheels /wheels
COPY requirements.txt ./
RUN pip install --no-cache-dir --no-index --find-links=/wheels -r requirements.txt \
    && rm -rf /wheels
COPY manage.py ./
COPY config/ config/
COPY router/ router/
RUN DJANGO_DEBUG=1 ROUTER_SQLITE=1 python manage.py compilemessages \
    && DJANGO_DEBUG=1 ROUTER_SQLITE=1 python manage.py collectstatic --noinput
USER router
CMD ["uvicorn", "config.asgi:application", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers", "--no-access-log"]
