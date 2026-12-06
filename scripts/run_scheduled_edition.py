"""Check the three official publishers at the most recent Shanghai 09:00 boundary."""

import argparse
import os
from datetime import datetime
from pathlib import Path

from ai_buzz_radar.agent import TIMEZONE
from ai_buzz_radar.models import DATABASE_PATH
from ai_buzz_radar.official import check, scheduled_day
from ai_buzz_radar.pages import publish_official
from ai_buzz_radar.store import Store


def run(output, now, *, publisher=None, retry_partial=False):
    with Store(Path(os.getenv("RADAR_DB", DATABASE_PATH))).run_lock():
        result = check(output, scheduled_day(now), publisher=publisher, retry_partial=retry_partial)
    print(f"{result['day']}: {result['status']}; latest editorial update {result['updated']}")
    return 0


if __name__ == "__main__":
    project = Path(__file__).resolve().parents[1]
    os.chdir(project)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", action="store_true", help="Check and render locally")
    parser.add_argument("--retry-partial", action="store_true", help="Retry an incomplete check")
    args = parser.parse_args()
    raise SystemExit(
        run(
            project / "examples",
            datetime.now(TIMEZONE),
            publisher=None if args.local else publish_official,
            retry_partial=args.retry_partial,
        )
    )
