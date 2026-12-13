"""Serve the self-contained daily HTML editions from the generator's output directory."""

from datetime import date
from pathlib import Path

from flask import Flask, abort, send_from_directory

from ai_buzz_radar.official import FEATURE_FILES, TECH_GUIDE

app = Flask(__name__, static_folder=None)
OUTPUT = Path(__file__).resolve().parents[2] / "examples"


@app.get("/")
@app.get("/index.html")
def latest():
    return send_from_directory(OUTPUT, "index.html", max_age=0)


@app.get("/<name>.html")
def column(name):
    filename = f"{name}.html"
    if filename not in (*FEATURE_FILES, TECH_GUIDE):
        abort(404)
    return send_from_directory(OUTPUT, filename)


@app.get("/agent-reading-<day>.html")
def dated(day):
    try:
        canonical = date.fromisoformat(day).isoformat()
    except ValueError:
        abort(404)
    if day != canonical:
        abort(404)
    return send_from_directory(OUTPUT, f"agent-reading-{canonical}.html", max_age=0)
