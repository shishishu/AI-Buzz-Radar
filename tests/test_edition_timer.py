import json
import re
import tempfile
import unittest
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import Mock, patch

from ai_buzz_radar import official
from scripts import run_scheduled_edition as timer


class EditionTimerTest(unittest.TestCase):
    def test_labels_use_legacy_and_rolling_editions_at_last_content_update(self):
        initial = json.loads(official.BASELINE.read_bytes())
        rows = initial["articles"]
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "examples"
            (out / "editions").mkdir(parents=True)
            legacy = {"articles": [{"url": "https://example.org/return/"}]}
            (out / "editions/2026-11-21.json").write_text(json.dumps(legacy))
            state = {
                **initial,
                "day": "2026-12-03",
                "updated": "2026-12-02",
                "articles": [
                    rows[0],
                    {**rows[1], "url": "https://example.org/return"},
                    {**rows[2], "url": "https://example.org/new"},
                ],
            }
            page = official.BeautifulSoup(official.render(out, state), "html.parser")
            self.assertEqual(
                [el.text for el in page.select('.pick-status [lang="zh-CN"]')],
                ["连续入选", "再次推荐", "首次入选"],
            )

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
            empty = official.Shortlist(candidates=[], rationale="Routine")
            client.ask.return_value = (empty, "c")
            with patch.object(official, "recall", return_value=initial["recall"]):
                held = official.check(output, day, client=client, publisher=publisher)
            self.assertEqual((held["status"], held["updated"]), ("held", "2026-12-01"))
            checked_date = b'<time datetime="2026-12-02">2026-12-02</time>'
            initial_date = b'<time datetime="2026-12-01">2026-12-01</time>'
            self.assertIn(checked_date, html.read_bytes())
            marker = rb'<meta name="radar-revision" content="[a-f0-9]{20}">'
            without_marker = re.sub(marker, b"", html.read_bytes())
            self.assertEqual(
                without_marker.replace(checked_date, initial_date), re.sub(marker, b"", original)
            )
            official.check(output, day, publisher=publisher)
            publisher.assert_called_once()
            self.assertIsNone(publisher.call_args.args[1])
            publisher.reset_mock()
            client.ask.assert_called_once()
            self.assertEqual(held["decision"]["funnel"]["existing"], len(initial["recall"]) - 3)
            self.assertEqual(held["decision"]["funnel"]["new_or_revised"], 0)
            # A fresh but weak post can be declined after review.
            url = "https://openai.com/index/one-update"
            candidate = {**current[1], "url": url, "title": "New post"}
            pool = {**initial["recall"], url: candidate}
            body = b"<article>" + b"Evidence from the article. " * 20 + b"</article>"
            client.ask.side_effect = [
                (empty, "c"),
                (official.Verdict(changes=[], rationale="Weak"), "f"),
            ]
            with patch.object(official, "recall", return_value=pool):
                review = official.check(
                    output, day.replace(day=3), client=client, loader=lambda _: body
                )
            self.assertEqual(review["decision"]["full_reads"], [url])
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
                (empty, "c"),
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

    def test_existing_pool_can_replace_pick_without_new_posts(self):
        initial = json.loads(official.BASELINE.read_bytes())
        current = initial["articles"]
        urls = [u for u in initial["recall"] if u not in {a["url"] for a in current}][:3]
        existing = {u: initial["recall"][u] for u in urls}
        nominations = [official.Nomination(url=u, reason="Distinct topic") for u in urls]
        change = official.Replacement(
            replace_url=current[0]["url"],
            url=urls[0],
            reason="Stronger evidence",
            figure=None,
            zh=current[0]["zh"],
            en=current[0]["en"],
        )
        client = Mock()
        client.ask.side_effect = [
            (official.Shortlist(candidates=nominations, rationale="Compare"), "c"),
            (official.Verdict(changes=[change], rationale="Better"), "f"),
        ]
        loader = Mock(return_value=b"<article>" + b"Primary evidence. " * 30 + b"</article>")
        changes, audit = official.decide(
            current,
            {},
            existing,
            {urls[1]: "2026-12-01"},
            date(2026, 12, 2),
            client,
            loader,
            Path("."),
        )
        self.assertEqual(changes[current[0]["url"]]["url"], urls[0])
        self.assertEqual(audit["full_reads"], [urls[0], urls[2]])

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
