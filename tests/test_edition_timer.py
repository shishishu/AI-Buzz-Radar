import json
import tempfile
import unittest
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import Mock, patch

from ai_buzz_radar import official
from scripts import run_scheduled_edition as timer


class EditionTimerTest(unittest.TestCase):
    def test_shanghai_boundary(self):
        self.assertEqual(
            timer.scheduled_day(datetime(2026, 1, 1, 0, 59, tzinfo=UTC)), date(2025, 12, 31)
        )
        self.assertEqual(timer.scheduled_day(datetime(2026, 1, 1, 1, tzinfo=UTC)), date(2026, 1, 1))

    def test_rolling_home_and_publish_retry(self):
        initial = json.loads(official.BASELINE.read_bytes())
        current = initial["articles"]
        day = date(2026, 12, 2)
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / "examples"
            official.check(output, date(2026, 12, 1))
            html = output / "index.html"
            original = html.read_bytes()
            publisher = Mock()
            client = Mock()
            with patch.object(official, "recall", return_value=initial["recall"]):
                held = official.check(output, day, client=client, publisher=publisher)
            self.assertEqual((held["status"], held["updated"]), ("held", "2026-12-01"))
            checked_date = b'<time datetime="2026-12-02">2026-12-02</time>'
            initial_date = b'<time datetime="2026-12-01">2026-12-01</time>'
            self.assertIn(checked_date, html.read_bytes())
            self.assertEqual(html.read_bytes().replace(checked_date, initial_date), original)
            official.check(output, day, publisher=publisher)
            publisher.assert_called_once()
            self.assertIsNone(publisher.call_args.args[1])
            publisher.reset_mock()
            client.ask.assert_not_called()
            # A fresh but weak post can be declined after review.
            url = "https://openai.com/index/one-update"
            candidate = {**current[1], "url": url, "title": "New post"}
            pool = {**initial["recall"], url: candidate}
            client.ask.return_value = (official.Shortlist(candidates=[], rationale="Routine"), "r")
            with patch.object(official, "recall", return_value=pool):
                review = official.check(output, day.replace(day=3), client=client)
            self.assertEqual(review["status"], "held")
            self.assertEqual(review["articles"], current)
            # The next material update keeps the two other cards byte-for-byte.
            pool[url] = {**candidate, "description": "New comparative evidence"}
            change = official.Replacement(
                replace_url=current[1]["url"],
                url=url,
                reason="An improved measurement",
                figure=official.FigurePick(
                    index=0, zh="研究任务的完成率", en="Task completion rates"
                ),
                zh=current[1]["zh"],
                en=current[1]["en"],
            )
            client.ask.side_effect = [
                (
                    official.Shortlist(
                        candidates=[official.Nomination(url=url, reason="Evidence")],
                        rationale="Compare",
                    ),
                    "c",
                ),
                (official.Verdict(changes=[change], rationale="Better evidence"), "f"),
            ]
            image_url = "https://images.ctfassets.net/test-figure.webp"
            article = (
                b'<article><figure><img src="https://images.ctfassets.net/test-figure.webp" '
                b'alt="Task completion rates"></figure>'
                + b"Measured improvement. " * 35
                + b"</article>"
            )
            assets = {
                url: article,
                image_url: (
                    official.ROOT / "src/ai_buzz_radar/static/agent-memory-hierarchy.webp"
                ).read_bytes(),
            }
            loader = Mock(side_effect=assets.__getitem__)
            publisher.side_effect = OSError("Offline")
            changed_day = day.replace(day=4)
            with patch.object(official, "recall", return_value=pool), self.assertRaises(OSError):
                official.check(
                    output, changed_day, client=client, loader=loader, publisher=publisher
                )
            publisher.side_effect = None
            with patch.object(official, "recall", side_effect=AssertionError):
                changed = official.check(output, changed_day, publisher=publisher)
                official.check(output, changed_day, publisher=publisher)
            self.assertEqual(changed["updated"], str(changed_day))
            self.assertEqual(changed["articles"][::2], current[::2])
            self.assertEqual(changed["articles"][1]["figure"]["source"], image_url)
            self.assertEqual(publisher.call_count, 2)
            self.assertEqual(publisher.call_args.args[1], changed_day)
            self.assertIn(official.FEATURE, publisher.call_args.args[2])
            self.assertEqual(
                (output / official.FEATURE).read_bytes(),
                (official.ROOT / "doc" / official.FEATURE).read_bytes(),
            )

    def test_failed_index_does_not_advance_check(self):
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / "examples"
            original = official.check(output, date(2026, 12, 1))
            with patch.object(official, "discover", return_value=([], ["missing feed"])):
                with self.assertRaises(RuntimeError):
                    official.check(output, date(2026, 12, 2))
            self.assertFalse(
                (output.parent / "selection-records/official/2026-12-02.json").exists()
            )
            self.assertEqual(
                (output / "index.html").read_bytes(), official.render(output, original)
            )
