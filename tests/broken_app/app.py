"""A release that starts but does not work. The deployment must refuse it."""
from flask import Flask

app = Flask(__name__)


@app.get("/healthz")
def healthz():
    return "this version is broken", 500
