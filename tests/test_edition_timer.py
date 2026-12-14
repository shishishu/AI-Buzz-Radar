import json
import re
import tempfile
import unittest
from datetime import UTC, date, datetime
from http.client import IncompleteRead
from pathlib import Path
from unittest.mock import Mock, patch

from ai_buzz_radar import edition_web, official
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

    def test_preview_serves_the_tech_archive_and_site_icons(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            official.render(output, json.loads(official.BASELINE.read_bytes()))
            with patch.object(edition_web, "OUTPUT", output):
                client = edition_web.app.test_client()
                icons = {"radar-icon.svg", "radar-icon-32.png", "radar-touch.png"}
                for name in ("index.html", *official.FEATURE_FILES, *official.TECH_GUIDES):
                    page = official.BeautifulSoup((output / name).read_bytes(), "html.parser")
                    links = page.select('link[rel="icon"], link[rel="apple-touch-icon"]')
                    self.assertEqual({link["href"] for link in links}, icons, name)
                for name in (
                    *icons,
                    *official.TECH_GUIDES,
                    *official.TECH_ASSETS,
                    official.FEATURE_STYLESHEET,
                ):
                    with client.get("/" + name) as response:
                        self.assertEqual(response.status_code, 200, name)
                        self.assertEqual(response.data, (output / name).read_bytes())
                (output / "unlisted.html").write_text("private draft")
                self.assertEqual(client.get("/unlisted.html").status_code, 404)

    def test_shanghai_boundary(self):
        self.assertEqual(
            timer.scheduled_day(datetime(2026, 1, 1, 0, 59, tzinfo=UTC)), date(2025, 12, 31)
        )
        self.assertEqual(timer.scheduled_day(datetime(2026, 1, 1, 1, tzinfo=UTC)), date(2026, 1, 1))

    def test_same_day_archive_edit_republishes_standalone(self):
        day = date(2026, 12, 2)
        state = {**json.loads(official.BASELINE.read_bytes()), "day": str(day), "status": "held"}
        publisher = Mock()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            docs = root / "doc"
            docs.mkdir()
            for name in official.FEATURE_OUTPUTS:
                (docs / name).parent.mkdir(exist_ok=True, parents=True)
                (docs / name).write_bytes((official.ROOT / "doc" / name).read_bytes())
            records = root / "selection-records/official"
            records.mkdir(parents=True)
            (records / f"{day}.json").write_text(json.dumps(state))
            archive = docs / official.FEATURE_FILES[1]
            revised = archive.read_bytes().replace(b"</body>", b"<!-- edit -->\n</body>")

            with patch.object(official, "ROOT", root):
                official.check(root / "examples", day, publisher=publisher)
                archive.write_bytes(revised)
                official.check(root / "examples", day, publisher=publisher)
                official.check(root / "examples", day, publisher=publisher)

            self.assertEqual(publisher.call_count, 2)
            first, second = publisher.call_args_list
            self.assertNotEqual(first.args[0], second.args[0])
            self.assertIsNone(second.args[1])
            self.assertEqual(second.args[2][archive.name], revised)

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
            with patch.object(official, "recall", return_value=(initial["recall"], [])):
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
            with patch.object(official, "recall", return_value=(pool, [])):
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
            loader = Mock(side_effect=[assets[url], IncompleteRead(b""), assets[image_url]])
            publisher.side_effect = OSError("Offline")
            changed_day = day.replace(day=4)
            with (
                patch.object(official, "recall", return_value=(pool, [])),
                self.assertRaises(OSError),
            ):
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
            self.assertEqual(
                [call.args[0] for call in loader.call_args_list], [url, image_url, image_url]
            )
            self.assertEqual(publisher.call_count, 2)
            self.assertEqual(publisher.call_args.args[1], changed_day)
            self.assertIn(official.FEATURE, publisher.call_args.args[2])
            self.assertEqual(
                publisher.call_args.args[2][official.FEATURE_STYLESHEET],
                (official.ROOT / "doc" / official.FEATURE_STYLESHEET).read_bytes(),
            )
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

    def test_partial_check_can_publish_a_verified_replacement(self):
        day = date(2026, 12, 2)
        initial = json.loads(official.BASELINE.read_bytes())
        current = initial["articles"]
        openai = official.OFFICIAL[2]
        deepmind = official.OFFICIAL[-1]
        readable, unreadable = [f"https://openai.com/index/{slug}" for slug in ("new", "offline")]
        items = "".join(
            f"<item><title>{title}</title><link>{url}</link>"
            "<pubDate>Tue, 02 Dec 2026 00:00:00 GMT</pubDate></item>"
            for title, url in (("Verified", readable), ("Offline", unreadable))
        )
        feed = f"<rss><channel>{items}</channel></rss>".encode()
        article = b"<article>" + b"Verified result from the original. " * 15 + b"</article>"
        loader = Mock(
            side_effect=[
                OSError("Reset"),
                feed,
                b"\x00",
                b"\x00",
                article,
                b"<main>Unavailable</main>",
                OSError("Reset"),
            ]
        )
        client = Mock()
        replacement = official.Replacement(
            replace_url=current[1]["url"],
            url=readable,
            reason="A verified new result",
            figure=None,
            zh=current[1]["zh"],
            en=current[1]["en"],
        )
        client.ask.return_value = (
            official.Verdict(changes=[replacement], rationale="Evidence"),
            "c",
        )
        publisher = Mock()
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(official, "OFFICIAL", (openai, deepmind)),
        ):
            output = Path(root) / "examples"
            state = official.check(output, day, client=client, loader=loader, publisher=publisher)
            html = official.BeautifulSoup((output / "index.html").read_bytes(), "html.parser")
        self.assertEqual(state["status"], "changed")
        self.assertEqual(state["decision"]["full_reads"], [readable])
        self.assertEqual(state["decision"]["funnel"]["new_read"], 1)
        self.assertIn(unreadable, state["decision"]["article_warnings"])
        self.assertIn(deepmind.index, state["source_warnings"][0])
        status = html.select_one("#daily .check-status")
        self.assertIn("部分检查", status.summary.get_text())
        self.assertIn("Google DeepMind", status.get_text())
        self.assertIn("RSS 解析失败", status.get_text())
        self.assertIn("1 篇原文读取失败", status.get_text())
        updated = html.template.select_one(".hero h1 + .feature-revision time")
        latest = official.BeautifulSoup(
            publisher.call_args.args[2][official.FEATURE_FILES[0]], "html.parser"
        )
        self.assertEqual(
            updated["datetime"],
            latest.select_one('meta[property="article:modified_time"]')["content"],
        )
        self.assertEqual(state["articles"][1]["url"], readable)
        self.assertEqual(publisher.call_args.args[1], day)
        self.assertEqual(
            [call.args[0] for call in loader.call_args_list],
            [
                openai.index,
                openai.index,
                deepmind.index,
                deepmind.index,
                readable,
                unreadable,
                unreadable,
            ],
        )

    def test_same_day_partial_retry_preserves_picks_and_saves_original_report(self):
        initial = json.loads(official.BASELINE.read_bytes())
        day = date(2026, 12, 2)
        saved = {
            **initial,
            "day": str(day),
            "updated": str(day),
            "status": "changed",
            "source_warnings": ["Gemini offline"],
        }
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(official, "recall", return_value=(initial["recall"], [])) as recall,
            patch.object(official, "decide", return_value=({}, initial["decision"])) as decide,
        ):
            output = Path(root) / "examples"
            directory = output.parent / "selection-records/official"
            directory.mkdir(parents=True)
            record = directory / f"{day}.json"
            record.write_text(json.dumps(saved))
            publisher = Mock()
            official.check(output, day, publisher=publisher)
            recall.assert_not_called()

            recovered = official.check(output, day, publisher=publisher, retry_partial=True)
            official.check(output, day, publisher=publisher, retry_partial=True)
            recall.assert_called_once()
            self.assertEqual(decide.call_args.args[0], saved["articles"])
            self.assertEqual(recovered["articles"], saved["articles"])
            self.assertEqual(recovered["updated"], str(day))
            self.assertEqual(recovered["status"], "changed")
            self.assertEqual(recovered["source_warnings"], [])
            self.assertEqual(publisher.call_count, 2)
            self.assertEqual(publisher.call_args.args[1], day)
            archived = next((directory / "revisions").glob("*.json"))
            self.assertEqual(json.loads(archived.read_bytes()), saved)
            html = official.BeautifulSoup((output / "index.html").read_bytes(), "html.parser")
            self.assertIsNone(html.select_one(".check-status"))

    def test_partial_retry_uses_saved_indexes_when_only_an_article_failed(self):
        initial = json.loads(official.BASELINE.read_bytes())
        day = date(2026, 12, 2)
        selected = {row["url"] for row in initial["articles"]}
        url = next(url for url in initial["recall"] if url not in selected)
        prior_read = next(url for url in initial["recall"] if url in selected)
        decision = {"full_reads": [prior_read], "article_warnings": {url: "connection reset"}}
        saved = {**initial, "day": str(day), "source_warnings": [], "decision": decision}
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(official, "recall", side_effect=AssertionError),
            patch.object(official, "decide", return_value=({}, {"full_reads": [url]})) as decide,
        ):
            output = Path(root) / "examples"
            directory = output.parent / "selection-records/official"
            directory.mkdir(parents=True)
            (directory / f"{day}.json").write_text(json.dumps(saved))
            recovered = official.check(output, day, retry_partial=True)
            self.assertEqual(decide.call_args.args[1], {url: initial["recall"][url]})
            self.assertEqual(decide.call_args.args[2], {})
            self.assertEqual(recovered["recall"], saved["recall"])
            self.assertEqual(recovered["articles"], saved["articles"])
            self.assertEqual(recovered["decision"]["full_reads"], [prior_read, url])

    def test_all_failed_indexes_do_not_advance_check(self):
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / "examples"
            original = official.check(output, date(2026, 12, 1))
            publisher = Mock()
            loader = Mock(side_effect=OSError("missing feed"))
            with self.assertRaisesRegex(RuntimeError, "missing feed"):
                official.check(output, date(2026, 12, 2), loader=loader, publisher=publisher)
            publisher.assert_not_called()
            self.assertFalse(
                (output.parent / "selection-records/official/2026-12-02.json").exists()
            )
            self.assertEqual(
                (output / "index.html").read_bytes(), official.render(output, original)
            )

    def test_recovered_source_entries_are_not_mistaken_for_new_posts(self):
        initial = json.loads(official.BASELINE.read_bytes())
        partial_pool = {
            url: row for url, row in initial["recall"].items() if row["source"] != "Gemini"
        }
        self.assertLess(len(partial_pool), len(initial["recall"]))
        client = Mock()
        client.ask.return_value = (official.Shortlist(candidates=[], rationale="Hold"), "c")
        with tempfile.TemporaryDirectory() as root:
            output = Path(root) / "examples"
            with patch.object(official, "recall", return_value=(partial_pool, ["Gemini offline"])):
                official.check(output, date(2026, 12, 2), client=client)
            with patch.object(official, "recall", return_value=(initial["recall"], [])):
                state = official.check(output, date(2026, 12, 3), client=client)
            self.assertNotIn("部分检查", (output / "index.html").read_text())
        self.assertEqual(state["decision"]["funnel"]["new_or_revised"], 0)
        self.assertEqual(state["status"], "held")
