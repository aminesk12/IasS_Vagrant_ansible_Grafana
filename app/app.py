"""A small event log: enough of a service to have something worth not losing."""
import os
import socket
import time

import psycopg2
from flask import Flask, Response, jsonify, request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from psycopg2.pool import ThreadedConnectionPool

VERSION = os.getenv("APP_VERSION", "dev")
HOST = socket.gethostname()
REQUESTS = Counter("app_requests_total", "Requests", ["method", "path", "status"])
LATENCY = Histogram("app_request_seconds", "Time to answer", ["path"])

app = Flask(__name__)
pool = None


def query(sql, args=()):
    """Run one statement in its own transaction. A dead connection is thrown away."""
    global pool
    if pool is None:
        pool = ThreadedConnectionPool(0, 8, os.environ["DATABASE_URL"], connect_timeout=2)
    connection = pool.getconn()
    broken = True
    try:
        with connection, connection.cursor() as cursor:
            cursor.execute(sql, args)
            rows = cursor.fetchall() if cursor.description else []
        broken = False
        return rows
    finally:
        pool.putconn(connection, close=broken)


@app.before_request
def start():
    request.started = time.monotonic()


@app.after_request
def measure(response):
    path = request.url_rule.rule if request.url_rule else "unknown"
    REQUESTS.labels(request.method, path, response.status_code).inc()
    LATENCY.labels(path).observe(time.monotonic() - request.started)
    response.headers["X-Served-By"] = HOST
    return response


@app.errorhandler(psycopg2.Error)
def database_down(error):
    app.logger.error("database: %s", str(error).strip())
    return jsonify(error="database unavailable"), 503


@app.get("/")
def index():
    return jsonify(service="event log", version=VERSION, host=HOST)


@app.get("/healthz")
def healthz():
    query("select 1 from events limit 1")
    return jsonify(status="ok", version=VERSION)


@app.get("/events")
def events():
    limit = min(max(request.args.get("limit", 20, type=int), 1), 100_000)
    rows = query("select id, message, created_at from events order by id desc limit %s", (limit,))
    return jsonify([{"id": i, "message": m, "created_at": c.isoformat()} for i, m, c in rows])


@app.post("/events")
def add_event():
    message = (request.get_json(silent=True) or {}).get("message")
    if not isinstance(message, str) or not 1 <= len(message) <= 500:
        return jsonify(error="message must be a text of 1 to 500 characters"), 400
    return jsonify(id=query("insert into events (message) values (%s) returning id", (message,))[0][0]), 201


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), content_type=CONTENT_TYPE_LATEST)
