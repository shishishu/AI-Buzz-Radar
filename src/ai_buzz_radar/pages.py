"""Publish a verified daily edition to the radar directory of the personal Pages site."""

import hashlib
import os
import re
import subprocess
import sys
import time
from http.client import HTTPException
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from ai_buzz_radar.editions import Edition, verify_publication
from ai_buzz_radar.models import DATABASE_PATH
from ai_buzz_radar.store import Store

REPOSITORY = "https://github.com/shishishu/shishishu.github.io.git"
SITE_URL = "https://shishishu.github.io/radar/"
TRANSIENT_GIT_ERROR = re.compile(
    r"gnutls_handshake|SSL_connect|TLS connection|TLS handshake|connection reset|"
    r"could not resolve|failed to connect|remote end hung up|HTTP/2 stream|"
    r"returned error: 50[0234]",
    re.IGNORECASE,
)


def push_pages(html, day, repository=REPOSITORY, *, extras=None):
    for attempt in range(3):
        try:
            _push_pages(html, day, repository, extras=extras)
            return
        except subprocess.CalledProcessError as error:
            print(error.stderr or str(error), file=sys.stderr, flush=True)
            if attempt == 2 or not TRANSIENT_GIT_ERROR.search(error.stderr or ""):
                raise
        except subprocess.TimeoutExpired:
            if attempt == 2:
                raise
        print("GitHub connection interrupted. Retrying from a fresh checkout.", flush=True)
        time.sleep(2**attempt)


def _push_pages(html, day, repository, *, extras):
    # A fresh clone keeps the operator's homepage checkout and unrelated edits untouched.
    with TemporaryDirectory(prefix="radar-pages-") as work:
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}

        def git(*args):
            completed = subprocess.run(
                ["git", *args],
                cwd=work,
                env=env,
                check=True,
                timeout=120,
                stderr=subprocess.PIPE,
                text=True,
            )
            if completed.stderr:
                print(completed.stderr, end="", file=sys.stderr, flush=True)

        files = {"index.html": html, **(extras or {})}
        if day is not None:
            files[f"agent-reading-{day}.html"] = html
        git(
            "clone",
            "--depth=1",
            "--branch=main",
            "--no-checkout",
            repository,
            ".",
        )
        git("sparse-checkout", "set", "--no-cone", *(f"/radar/{name}" for name in files))
        git("checkout", "main")
        directory = Path(work) / "radar"
        if directory.is_symlink():
            raise ValueError("Unexpected symlink at radar/")
        directory.mkdir(exist_ok=True)
        changed = []
        for name, content in files.items():
            relative = Path(name)
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError(f"Invalid publication path: {name}")
            parent = directory
            for part in relative.parts[:-1]:
                parent = parent / part
                if parent.is_symlink():
                    raise ValueError(f"Unexpected symlink at {parent}")
                parent.mkdir(exist_ok=True)
            path = directory / relative
            if path.is_symlink():
                raise ValueError(f"Unexpected symlink at radar/{name}")
            if not path.exists() or path.read_bytes() != content:
                path.write_bytes(content)
                changed.append(f"radar/{name}")
        if changed:
            git("add", "--", *changed)
            git(
                "-c",
                "user.name=AI Buzz Radar",
                "-c",
                "user.email=shishishu@users.noreply.github.com",
                "commit",
                "-m",
                f"Publish Agent Systems Daily for {day}" if day else "Update Radar check date",
                "--",
                *changed,
            )
            # A concurrent push fails normally; the timer retries from the new remote HEAD.
            git("push", "origin", "HEAD:main")


def wait_for_pages(html, day, *, extras=None):
    digest = hashlib.sha256(html).hexdigest()
    pending = {SITE_URL: digest}
    if day is not None:
        pending[f"{SITE_URL}agent-reading-{day}.html"] = digest
    for name, content in (extras or {}).items():
        pending[SITE_URL + name] = hashlib.sha256(content).hexdigest()
    deadline = time.monotonic() + 300
    while pending:
        for url in tuple(pending):
            try:
                with urlopen(
                    f"{url}?edition={digest[:16]}&check={time.time_ns()}", timeout=15
                ) as r:
                    if hashlib.sha256(r.read()).hexdigest() == pending[url]:
                        del pending[url]
            except (OSError, HTTPException) as exc:
                print(f"Awaiting GitHub Pages at {url}: {exc}", flush=True)
        if pending:
            if time.monotonic() >= deadline:
                raise RuntimeError(f"HTML not yet verified on GitHub Pages: {sorted(pending)}")
            time.sleep(10)


def publish_pages(output, day, record):
    with Store(Path(os.getenv("RADAR_DB", DATABASE_PATH))).run_lock():
        data = (output / "editions" / f"{day}.json").read_bytes()
        if record.get("edition_sha256") != hashlib.sha256(data).hexdigest():
            raise ValueError("Selection record does not match the edition being published")
        verify_publication(output, Edition.model_validate_json(data), record, latest=True)
        html = (output / "index.html").read_bytes()
        push_pages(html, day)
    wait_for_pages(html, day)
    print(f"Verified {day} at {SITE_URL}", flush=True)


def publish_official(html, day, extras):
    revision = re.search(rb'<meta name="radar-revision" content="([a-f0-9]{20})">', html)
    if revision is None:
        raise ValueError("Radar homepage revision is missing")
    version = revision[1]
    extras = {
        **extras,
        "latest.txt": version + b"\n",
        f"latest-{version.decode()}.html": html,
    }
    push_pages(html, day, extras=extras)
    wait_for_pages(html, day, extras=extras)
