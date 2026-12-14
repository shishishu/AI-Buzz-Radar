"""Rolling three-story desk for the Radar homepage and its Shanghai timer."""

import base64
import hashlib
import json
import random
import re
from dataclasses import asdict
from datetime import date, timedelta
from functools import partial
from mimetypes import guess_type
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from jinja2 import Environment, PackageLoader, select_autoescape
from pydantic import Field, model_validator

from ai_buzz_radar.blogs import (
    SOURCE_READ_ERRORS,
    SOURCES,
    Source,
    discover,
    fetch,
    read_with_retry,
)
from ai_buzz_radar.codex_cli import CodexCLI
from ai_buzz_radar.editions import article_identity
from ai_buzz_radar.models import Record
from ai_buzz_radar.publisher_images import (
    ImageChoice,
    image_candidates,
    image_catalog,
    save_original,
)

ROOT = Path(__file__).resolve().parents[2]
FEATURE = "yao-tsinghua-2026-11-18-v1.3.html"
# Editorial order: the first feature opens when the reader enters the tab.
FEATURE_FILES = ("weng-harness-2026-12-09.html", "zhang-tsinghua-2026-12-02-v1.0.html", FEATURE)
FEATURE_STYLESHEET = "radar-feature-typography.css"
FEATURE_ASSETS = (
    "radar-icon.svg",
    "radar-icon-32.png",
    "radar-touch.png",
    "weng-dgm-figure-1.png",
    "weng-ace-figure-4.png",
    "weng-self-harness-figure-7.png",
    "weng-rsi-orders.png",
    "weng-rsi-orders.pdf",
)
TECH_GUIDES = ("transformer-inference.html", "prefill-decode.html")
TECH_ASSETS = (
    "scaling-book-07/2d-weight-stationary.png",
    "scaling-book-07/all-gather.gif",
    "scaling-book-07/batch-scaling-latency.png",
    "scaling-book-07/batch-scaling-throughput.png",
    "scaling-book-07/batched-prefill.png",
    "scaling-book-07/cached-inference.png",
    "scaling-book-07/continuous-batching.gif",
    "scaling-book-07/disaggregation.png",
    "scaling-book-07/esta-figure.png",
    "scaling-book-07/gmqa.png",
    "scaling-book-07/interleaving.png",
    "scaling-book-07/kv-sharing.png",
    "scaling-book-07/latency-cost.png",
    "scaling-book-07/naive-inference.png",
    "scaling-book-07/paged-attention.png",
    "scaling-book-07/prefix-caching-trie.png",
    "scaling-book-07/spec-sampling1.png",
    "scaling-book-07/spec-sampling2.png",
    "scaling-book-07/spec-sampling3.png",
)
FEATURE_OUTPUTS = (*FEATURE_FILES, FEATURE_STYLESHEET, *FEATURE_ASSETS, *TECH_GUIDES, *TECH_ASSETS)
FIRST_DAY = date(2026, 12, 1)
BASELINE = ROOT / "editorial/official-start.json"
ENV = Environment(loader=PackageLoader("ai_buzz_radar"), autoescape=select_autoescape())
GOOGLE = "https://blog.google/"
OFFICIAL = (
    *SOURCES[:2],
    Source("OpenAI", "https://openai.com/news/rss.xml", ("/index/",), True),
    Source(
        "Gemini",
        GOOGLE + "innovation-and-ai/models-and-research/gemini-models/rss/",
        ("/innovation-and-ai/",),
        True,
    ),
    Source(
        "Gemini",
        GOOGLE + "innovation-and-ai/technology/developers-tools/rss/",
        ("/innovation-and-ai/",),
        True,
    ),
    Source(
        "Gemini",
        GOOGLE + "products-and-platforms/products/gemini/rss/",
        ("/products-and-platforms/",),
        True,
    ),
    Source("Gemini", "https://deepmind.google/blog/rss.xml", ("/blog/",), True),
)


def recall(day, loader=fetch):
    rows, warnings = discover(day, 31, loader, OFFICIAL, attempts=2)
    result = {}
    for row in rows:
        if (
            row.source == "Gemini"
            and "gemini" not in (row.title + " " + row.description + " " + row.url).lower()
        ):
            continue
        result[row.url] = {
            **asdict(row),
            "published": str(row.published),
            "source": row.source.split()[0],
        }
    return result, warnings


class Copy(Record):
    topic: str
    summary: str
    emphasis: str
    thinking: str

    @model_validator(mode="after")
    def highlight_matches_summary(self):
        if not self.emphasis.strip() or self.emphasis not in self.summary:
            raise ValueError("Highlight one exact phrase from the summary")
        return self


class Nomination(Record):
    url: str
    reason: str


class Shortlist(Record):
    candidates: list[Nomination] = Field(max_length=6)
    rationale: str


class FigurePick(Record):
    index: int = Field(ge=0)
    zh: str = Field(min_length=1, max_length=240)
    en: str = Field(min_length=1, max_length=240)


class Replacement(Record):
    replace_url: str
    url: str
    reason: str = Field(min_length=8)
    figure: FigurePick | None
    zh: Copy
    en: Copy


class Verdict(Record):
    changes: list[Replacement] = Field(max_length=3)
    rationale: str


def article_text(url, data):
    soup = BeautifulSoup(data, "html.parser")
    body = soup.select_one("[data-article-body], .article-body, .uni-article-body") or (
        soup.select_one("article") or soup.select_one("main")
    )
    if body is None:
        raise ValueError(f"Missing article body: {url}")
    text = " ".join(" ".join(body.stripped_strings).split())
    if len(text) < 300:
        raise ValueError(f"Incomplete article: {url}")
    return text


CRITERIA = (
    "Relevance and importance to Agent developers; specific new insight or method; "
    "strength and scope of primary evidence; practical value and limits; "
    "incremental perspective versus the three current picks. No vendor quotas."
)


def decide(current, fresh, existing, last_read, day, client, loader, output):
    requests = []

    def nominate(pool, instruction):
        shortlist, request = client.ask(
            instruction + " " + CRITERIA + " Explain nominations and rationale in Chinese.",
            Shortlist,
            {
                "current": current,
                "candidates": [
                    {**row, "last_read": last_read.get(url)} for url, row in pool.items()
                ],
            },
        )
        urls = [entry.url for entry in shortlist.candidates]
        if len(urls) != len(set(urls)) or not set(urls) <= pool.keys():
            raise ValueError("Unknown or duplicate nomination")
        requests.append(request)
        return shortlist

    if len(fresh) <= 6:
        new = Shortlist(
            candidates=[Nomination(url=u, reason="新增或目录有变化，直接精读") for u in fresh],
            rationale="六篇以内全部精读",
        )
    else:
        new = nominate(fresh, "Nominate up to six strongest fresh articles for full reading.")
    old = Shortlist(candidates=[], rationale="已有候选池为空")
    if existing:
        old = nominate(
            existing,
            "Reconsider the ENTIRE existing pool. Rank up to six plausible "
            "challengers. Rank a strong missing perspective first. For the remainder "
            "seek varied topics with credible evidence, favoring less recently read "
            "articles. Omit weak candidates; zero is valid.",
        )
    revisit = old.candidates[:1]
    if len(old.candidates) > 1:
        options = old.candidates[1:]
        oldest = min(last_read.get(item.url, "") for item in options)
        options = sorted(
            (item for item in options if last_read.get(item.url, "") == oldest),
            key=lambda item: item.url,
        )
        revisit.append(random.Random(str(day)).choice(options))
    nominations = new.candidates + revisit
    candidates = {**existing, **fresh}
    texts = {}
    images = {}
    article_warnings = {}
    figure_warnings = {}

    def read_article(url):
        data = loader(url)
        return data, article_text(url, data)

    for row in nominations:
        try:
            data, texts[row.url] = read_with_retry(read_article, row.url, attempts=2)
        except SOURCE_READ_ERRORS as error:
            article_warnings[row.url] = str(error)
            continue
        try:
            images[row.url] = image_candidates(data, row.url)
        except ValueError as error:
            figure_warnings[row.url] = str(error)
            images[row.url] = []
    audit = {
        "new_shortlist": new.model_dump(),
        "existing_shortlist": old.model_dump(),
        "full_reads": list(texts),
        "article_warnings": article_warnings,
        "figure_warnings": figure_warnings,
        "requests": requests,
        "criteria": CRITERIA,
        "funnel": {
            "new_or_revised": len(fresh),
            "existing": len(existing),
            "new_read": sum(row.url in texts for row in new.candidates),
            "existing_read": sum(row.url in texts for row in revisit),
        },
    }
    if not texts:
        return {}, audit
    decision, fine_id = client.ask(
        CRITERIA + " Retain current picks unless a challenger offers a material improvement. "
        "In rationale discuss every challenger in Chinese with a concrete source detail, "
        "including why each held-out article loses to the current mix. "
        "For each replacement explain the comparison using the supplied article. "
        "Select exactly one listed publisher figure when it directly illustrates the result or "
        "mechanism. Supply its index and concise captions in both languages. Use null when "
        "no original adds insight. Prefer mechanisms, relationships or revealing comparisons. "
        "A chart must show a pattern or boundary that the summary's numbers alone do not convey. "
        "Skip decorative covers, logos and related posts. "
        "Only select from supplied full texts, only "
        "Gemini-related work from Google. Write precise compact Chinese and English notes. "
        "topic is a brief topical label. Write two short, self-contained paragraphs per language. "
        "The folded summary must let a newcomer anticipate the whole article: explain what the "
        "author investigated or introduced, what changed in understanding or practice, and the "
        "mechanism or scoped evidence behind it. Choose the comparison that makes it clear. "
        "For a framework explain how the pieces fit; a vivid anecdote alone is insufficient. "
        "Use emphasis for one brief exact substring of the summary that carries the main finding. "
        "In thinking, build from a specific finding in this article to one consequential open "
        "question, design choice, or emerging trend. Explain who faces it, the trade-off, and "
        "what observation might distinguish possible answers. A trend needs evidence in the "
        "supplied material; otherwise frame it as a possibility. Avoid summary repetition, "
        "stock advice, and questions that could follow any article. Aim for about 90–160 Chinese "
        "characters or 45–85 English words per paragraph, with flexibility for substance. "
        "Keep both languages equivalent. Distinguish author measurements from interpretation. "
        "No cosmetic rewrites. Zero is valid.",
        Verdict,
        {
            "current": current,
            "challengers": [
                {**candidates[url], "body": text[:45000], "figures": image_catalog(images[url])}
                for url, text in texts.items()
            ],
        },
    )
    current_urls = {item["url"] for item in current}
    added, removed = set(), set()
    for change in decision.changes:
        if (
            change.url not in texts
            or change.url in added
            or change.replace_url in removed
            or change.replace_url not in current_urls
            or change.url in current_urls
        ):
            raise ValueError("Invalid replacement in editorial decision")
        added.add(change.url)
        removed.add(change.replace_url)
    requests.append(fine_id)
    audit["verdict"] = decision.model_dump()
    replacements = {}
    for change in decision.changes:
        row = {**candidates[change.url], **change.model_dump(exclude={"replace_url", "figure"})}
        if pick := change.figure:
            choice = ImageChoice(
                index=pick.index, title="Original figure", caption=pick.en, alt=pick.en
            )
            image_audit = {}
            image = save_original(
                choice,
                images[change.url],
                output,
                partial(read_with_retry, loader, attempts=2),
                audit=image_audit,
            )
            if image:
                row["figure"] = {
                    "original": image.filename,
                    "source": image.asset_url,
                    "zh": pick.zh,
                    "en": pick.en,
                }
            else:
                figure_warnings[change.url] = image_audit["reason"]
        replacements[change.replace_url] = row
    return replacements, audit


def write_bytes(path, data):
    if path.exists() and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        file.write(data)
    Path(file.name).replace(path)
    if path.suffix == ".html":
        path.chmod(0o644)


def prior_picks(output, before, baseline=BASELINE):
    """Publication history before this editorial update, including the archived format."""
    records = {}
    for path in (output / "editions").glob("????-??-??.json"):
        if path.stem < min(str(FIRST_DAY), before):
            records[path.stem] = path
    if str(FIRST_DAY) < before:
        records[str(FIRST_DAY)] = baseline
    for path in (output.parent / "selection-records/official").glob("????-??-??.json"):
        if path.stem < before:
            records[path.stem] = path
    seen, previous = set(), set()
    for day in sorted(records):
        articles = json.loads(records[day].read_bytes())["articles"]
        previous = {article_identity(article["url"]) for article in articles}
        seen.update(previous)
    return seen, previous


def source_check_issues(warnings):
    issues = []
    for warning in warnings:
        source = next((s for s in OFFICIAL if warning.startswith(f"{s.name} ({s.index}): ")), None)
        host = urlsplit(source.index).hostname if source else None
        name = (
            "Google DeepMind"
            if host == "deepmind.google"
            else (f"{source.name} ({host})" if source else "")
        )
        invalid_rss = bool(source and source.rss and re.search(r"line \d+, column \d+", warning))
        issues.append(dict(name=name, invalid_rss=invalid_rss))
    return issues


def render(output, state, *, baseline=BASELINE):
    seen, previous = prior_picks(output, state["updated"], baseline)
    rows = []
    for article in state["articles"]:
        row = dict(article)
        key = article_identity(row["url"])
        if key in previous:
            row["pick_status"] = ("连续入选", "Still featured")
        elif key in seen or row.get("returning"):
            row["pick_status"] = ("再次推荐", "Recommended again")
        else:
            row["pick_status"] = ("首次入选", "First appearance")
        if figure := row.get("figure"):
            asset = (
                output / "figures/originals" / figure["original"]
                if "original" in figure
                else Path(__file__).parent / "static" / figure["filename"]
            )
            row["image_data"] = (
                f"data:{guess_type(asset.name)[0]};base64,"
                + base64.b64encode(asset.read_bytes()).decode()
            )
        rows.append(row)
    typography = (ROOT / "doc" / FEATURE_STYLESHEET).read_bytes()
    write_bytes(output / FEATURE_STYLESHEET, typography)
    # A standalone edit should advance the revision even if its archive entry is unchanged.
    revision_hash = hashlib.sha256(typography)
    for asset in (*FEATURE_ASSETS, *TECH_ASSETS):
        content = (ROOT / "doc" / asset).read_bytes()
        revision_hash.update(content)
        write_bytes(output / asset, content)
    features = []
    for filename in FEATURE_FILES:
        original = (ROOT / "doc" / filename).read_bytes()
        revision_hash.update(original)
        document = BeautifulSoup(original, "html.parser")
        article = document.select_one("main")
        revision = document.select_one('meta[property="article:modified_time"]')
        feature = dict(
            filename=filename,
            title=article.select_one("h1").get_text(" ", strip=True),
            updated=date.fromisoformat(revision["content"]) if revision else None,
        )
        if not features:
            article.name = "article"
            for link in article.select('a[href^="#"]'):
                link["data-fragment"] = link["href"][1:]
                link["href"] = filename + link["href"]
            if filename == FEATURE:
                board = Path(__file__).parent / "static/yao-board.jpg"
                article.select_one("#board-image")["src"] = (
                    "data:image/jpeg;base64," + base64.b64encode(board.read_bytes()).decode()
                )
            # Keep the feature's typography isolated inside its own shadow root.
            styles = "\n".join(
                [
                    typography.decode(),
                    *(style.get_text() for style in document.select("head style")),
                ]
            )
            feature.update(
                styles=re.sub(r"\bbody(?=\s*\{)", ":host", styles.replace(":root", ":host")),
                article=str(article),
            )
        features.append(feature)
        write_bytes(output / filename, original)
    guides = []
    for filename in TECH_GUIDES:
        guide = (ROOT / "doc" / filename).read_bytes()
        revision_hash.update(guide)
        write_bytes(output / filename, guide)
        document = BeautifulSoup(guide, "html.parser")
        modified = document.select_one('meta[property="article:modified_time"]')
        guides.append(
            dict(
                filename=filename,
                title=document.select_one("h1").get_text(" ", strip=True),
                updated=date.fromisoformat(modified["content"]),
            )
        )
    html = (
        ENV.get_template("radar_home.html")
        .render(
            rows=rows,
            checked=state["day"],
            updated=state["updated"],
            source_issues=source_check_issues(state.get("source_warnings", [])),
            unread_articles=len(state["decision"].get("article_warnings", {})),
            features=features,
            guides=guides,
            revision="RADAR_HOME_REVISION",
        )
        .encode()
    )
    revision_hash.update(html)
    revision = revision_hash.hexdigest()[:20].encode()
    html = html.replace(b'content="RADAR_HOME_REVISION"', b'content="' + revision + b'"', 1)
    write_bytes(output / "index.html", html)
    return html


def check(
    output,
    day,
    *,
    client=None,
    loader=fetch,
    publisher=None,
    baseline=BASELINE,
    retry_partial=False,
):
    """Caller holds the run lock. Decision is durable before rendering or pushing."""
    directory = output.parent / "selection-records/official"
    path = directory / f"{day}.json"
    history = [json.loads(baseline.read_bytes())]
    for prior in sorted(directory.glob("????-??-??.json")):
        if prior.stem < str(day):
            history.append(json.loads(prior.read_bytes()))
        elif prior.stem > str(day):
            raise ValueError("Cannot replace a newer homepage with an older check")
    previous = history[-1]
    if str(day) < previous["day"]:
        raise ValueError("Check predates initial editorial selection")
    saved_bytes = path.read_bytes() if path.exists() else None
    state = json.loads(saved_bytes) if saved_bytes is not None else None
    retry_articles = False
    if (
        state is not None
        and retry_partial
        and (state.get("source_warnings") or state["decision"].get("article_warnings"))
    ):
        history.append(state)
        previous = state
        retry_articles = not state.get("source_warnings")
        state = None
    elif state is None and str(day) == previous["day"]:
        state = previous
    if state is None:
        current = previous["articles"]
        unread = previous["decision"].get("article_warnings", {})
        if retry_articles:
            pool, source_warnings = previous["recall"], []
            fresh = {url: pool[url] for url in unread}
            existing = {}
            reviewed = list(dict.fromkeys([*previous.get("reviewed", []), *fresh]))
        else:
            pool, source_warnings = recall(day, loader)
            known = {a["url"] for a in current}
            known_rows = {}
            # A feed returning after a partial check can still contain previously seen rows.
            for snapshot in reversed(history):
                known_rows = snapshot["recall"] | known_rows
                if not snapshot.get("source_warnings"):
                    break
            # Compare metadata too, so substantially revised listings can be reconsidered.
            fresh = {
                url: row
                for url, row in pool.items()
                if url not in known and (row != known_rows.get(url) or url in unread)
            }
            existing = {u: row for u, row in pool.items() if u not in known and u not in fresh}
            reviewed = [*fresh, *existing]
        last_read = {u: r["day"] for r in history for u in r["decision"].get("full_reads", [])}
        changes, audit = decide(
            current, fresh, existing, last_read, day, client or CodexCLI(), loader, output
        )
        if saved_bytes is not None:
            prior_reads = [url for url in previous["decision"].get("full_reads", []) if url in pool]
            audit = {
                **audit,
                "full_reads": list(dict.fromkeys([*prior_reads, *audit.get("full_reads", [])])),
            }
        seen = prior_picks(output, str(day), baseline)[0] if changes else set()
        articles = []
        for row in current:
            if replacement := changes.get(row["url"]):
                row = {**replacement, "returning": article_identity(replacement["url"]) in seen}
            articles.append(row)
        updated = str(day) if changes else previous["updated"]
        state = {
            "day": str(day),
            "updated": updated,
            "status": "changed" if updated == str(day) else "held",
            "source_warnings": source_warnings,
            "recall": pool,
            "reviewed": reviewed,
            "decision": audit,
            "articles": articles,
        }
        data = (json.dumps(state, ensure_ascii=False, indent=2) + "\n").encode()
        if saved_bytes is not None and saved_bytes != data:
            before = hashlib.sha256(saved_bytes).hexdigest()[:16]
            write_bytes(directory / "revisions" / f"{day}-{before}.json", saved_bytes)
        write_bytes(path, data)
    if path.exists():
        write_bytes(path.with_suffix(".md"), report_markdown(state).encode())
    html = render(output, state, baseline=baseline)
    # A held selection still advances the last successful check on the homepage.
    if publisher and day > date.fromisoformat(history[0]["day"]):
        receipt = directory / f"{day}.published"
        digest = hashlib.sha256(html).hexdigest().encode()
        if not receipt.exists() or receipt.read_bytes().strip() != digest:
            publisher(
                html,
                day if state["status"] == "changed" else None,
                {name: (output / name).read_bytes() for name in FEATURE_OUTPUTS},
            )
            write_bytes(receipt, digest + b"\n")
    return state


def scheduled_day(now):
    from ai_buzz_radar.agent import TIMEZONE

    return (now.astimezone(TIMEZONE) - timedelta(hours=9)).date()


def report_markdown(state):
    decision = state["decision"]
    lines = [
        f"# 日报检查 · {state['day']}",
        "",
        f"状态 {state['status']} · 最近更新 {state['updated']}",
        f"召回 {len(state['recall'])} 篇",
        "",
    ]
    for warning in state.get("source_warnings", []):
        lines.append(f"- 订阅源读取失败 · {warning}")
    for key, label in (("article_warnings", "原文读取失败"), ("figure_warnings", "配图读取失败")):
        for url, warning in decision.get(key, {}).items():
            lines.append(f"- {label} · {url} · {warning}")
    if lines[-1]:
        lines.append("")
    if f := decision.get("funnel"):
        lines += [
            f"新增或变更 {f['new_or_revised']} 篇，已有候选 {f['existing']} 篇",
            f"旧稿初选 {len(decision['existing_shortlist']['candidates'])} 篇",
            f"精读新增 {f['new_read']} 篇、旧稿 {f['existing_read']} 篇",
            f"换稿 {len(decision.get('verdict', {}).get('changes', []))} 篇，"
            f"最终展示 {len(state['articles'])} 篇",
            f"评估标准：{decision['criteria']}",
            "",
        ]
        lines += [f"- 精读 [{state['recall'][u]['title']}]({u})" for u in decision["full_reads"]]
    for stage in (
        decision,
        decision.get("new_shortlist", {}),
        decision.get("existing_shortlist", {}),
        decision.get("shortlist", {}),
        decision.get("verdict", {}),
    ):
        if stage.get("rationale"):
            lines.extend([stage["rationale"], ""])
    for change in decision.get("verdict", {}).get("changes", []):
        lines.extend([f"- {change['replace_url']} → {change['url']} · {change['reason']}", ""])
    lines += [f"- [{item['title']}]({item['url']})" for item in state["articles"]]
    return "\n".join(lines) + "\n"
