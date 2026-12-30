FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN apt-get update && apt-get install -y --no-install-recommends espeak-ng && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.txt \
    && groupadd --system --gid 10001 router \
    && useradd --system --uid 10001 --gid 10001 --no-create-home router \
    && mkdir -p /app/data \
    && chown router:router /app/data
COPY --chown=router:router . ./
USER router
EXPOSE 8787
CMD ["python", "route_hunter_runner.py", "--serve"]
