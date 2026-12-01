"""Serve the self-contained daily HTML editions from the generator's output directory."""

from datetime import date
from pathlib import Path

from flask import Flask, abort, send_from_directory

app = Flask(__name__, static_folder=None)
OUTPUT = Path(__file__).resolve().parents[2] / "examples"


@app.get("/")
@app.get("/index.html")
def latest():
    return send_from_directory(OUTPUT, "index.html", max_age=0)


@app.get("/yao-tsinghua-2026-11-18-v1.3.html")
def column():
    return send_from_directory(OUTPUT, "yao-tsinghua-2026-11-18-v1.3.html")


@app.get("/agent-reading-<day>.html")
def dated(day):
    try:
        canonical = date.fromisoformat(day).isoformat()
    except ValueError:
        abort(404)
    if day != canonical:
        abort(404)
    return send_from_directory(OUTPUT, f"agent-reading-{canonical}.html", max_age=0)
