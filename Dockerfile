FROM python:3.11-slim
COPY . /app
WORKDIR /app
CMD ["python","route_hunter_runner.py","--list-routes"]
