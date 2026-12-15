FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    ERP_DB=/data/erp.sqlite3
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 10001 erp \
    && useradd --uid 10001 --gid 10001 --home-dir /app --no-create-home erp \
    && install -d -m 0700 -o erp -g erp /data

COPY *.py ./
COPY static ./static
COPY ui-preview/web ./ui-preview/web
USER 10001:10001
EXPOSE 8000
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "2", "--threads", "3", "--timeout", "90", "--access-logfile", "-", "--access-logformat", "%(h)s %(m)s %(U)s %(s)s %(b)s", "--error-logfile", "-", "server:application"]
