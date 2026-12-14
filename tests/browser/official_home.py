"""Exercise the public reading flow on the generated rolling homepage."""

import json
import re
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from bs4 import BeautifulSoup
from playwright.sync_api import expect, sync_playwright

from ai_buzz_radar.official import BASELINE, FEATURE_FILES, ROOT, TECH_GUIDES, render


def check_feature_typography(page):
    width = page.locator("html").evaluate("() => innerWidth")
    expected_size = min(42, max(28, width * 0.036))
    size = page.locator(".hero h1").evaluate("el => parseFloat(getComputedStyle(el).fontSize)")
    assert abs(size - expected_size) < 0.01, (size, expected_size)
    intro = page.locator(".hero :is(.intro, .dek)")
    expect(intro).to_have_css("font-size", "16px")
    expect(intro).to_have_css("line-height", "28px")


def check_feature_dates(page):
    event = page.locator(".hero .kicker:has(time)")
    if event.count():
        expect(event).to_contain_text("活动时间")
    revision = page.locator(".hero h1 + .feature-revision")
    expect(revision).to_be_visible()
    expect(revision).to_contain_text("稿件更新")
    expect(revision).to_have_css("font-size", "13px")
    return revision.locator("time")


def modified_date(filename):
    article = BeautifulSoup((ROOT / "doc" / filename).read_bytes(), "html.parser")
    return article.select_one('meta[property="article:modified_time"]')["content"]


def check_standalone_features(browser):
    for width in (320, 1280):
        page = browser.new_page(viewport={"width": width, "height": 800})
        for filename in FEATURE_FILES:
            page.goto((ROOT / "doc" / filename).as_uri())
            check_feature_typography(page)
            date = check_feature_dates(page)
            expect(date).to_have_attribute("datetime", modified_date(filename))
            expect(page.locator(".mast time")).to_have_count(0)
            expect(page.get_by_role("link", name="返回最新专栏")).to_have_attribute(
                "href", "https://shishishu.github.io/radar/#column"
            )
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        page.close()


def check_refresh(browser, html):
    origin = "https://radar.test/radar/"
    old, new = "a" * 20, "b" * 20
    initial = origin + "?lang=en#column"
    target = origin + f"latest-{new}.html?lang=en#column"
    page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True)
    marker = r'(?<=<meta name="radar-revision" content=")[a-f0-9]{20}'
    manifest = old
    page.route(
        initial.split("#")[0],
        lambda route: route.fulfill(
            content_type="text/html",
            body=re.sub(marker, old, html),
        ),
    )
    page.route(
        origin + "latest.txt",
        lambda route: route.fulfill(
            content_type="text/plain",
            body=manifest,
        ),
    )
    page.route(
        origin + f"latest-{new}.html*",
        lambda route: route.fulfill(
            content_type="text/html",
            body=re.sub(marker, new, html),
        ),
    )
    with page.expect_response(origin + "latest.txt"):
        page.goto(initial)
    expect(page).to_have_url(initial)
    manifest = new
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(page).to_have_url(target)
    expect(page.locator("#tab-column")).to_have_attribute("aria-selected", "true")
    expect(page.locator("html")).to_have_attribute("lang", "en")
    page.close()


def check(page, url, *, touch, english):
    page.goto(url + ("?lang=en#daily" if english else "#daily"))
    mark = page.locator(".mast h1 img")
    expect(mark).to_be_visible()
    mark.evaluate("el => el.decode()")
    expect(page.locator(".mast h1")).to_have_accessible_name("AI Buzz Radar")
    top = page.locator(".back-top")
    expect(top).to_be_hidden()
    card = page.locator(".reading-card").first
    expect(card.locator("summary strong:visible")).to_have_count(1)
    card.locator("summary").click()
    expect(page.locator(".pick-status:visible")).to_have_count(3)
    figure = page.locator(".source-figure button").first
    if figure.count():
        figure.evaluate("button => { button.closest('details').open = true }")
        before = page.url
        figure.tap() if touch else figure.click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_be_visible()
        src = dialog.locator("img").get_attribute("src")
        assert src.startswith("data:image/") and src == figure.locator("img").get_attribute("src")
        assert page.url == before and len(page.context.pages) == 1
        close = dialog.get_by_role("button")
        expect(close).to_have_count(1)
        expect(close).to_have_text("×")
        original = page.viewport_size
        for width, height in ((original["width"], original["height"]), (844, 390)):
            page.set_viewport_size({"width": width, "height": height})
            img = dialog.locator("img")
            page.wait_for_function("document.querySelector('dialog img').naturalWidth > 0")
            box = img.bounding_box()
            ratio = img.evaluate("el => el.naturalWidth / el.naturalHeight")
            assert abs(box["width"] - min(width, height * ratio)) < 1
            assert abs(box["height"] - min(height, width / ratio)) < 1
        img.click()
        expect(dialog).to_be_visible()
        # Hit the letterbox on whichever axis is unused after rotation.
        x = 1 if box["x"] > 1 else width / 2
        y = 1 if box["y"] > 1 else height / 2
        if box["x"] > 1 or box["y"] > 1:
            if touch:
                page.touchscreen.tap(x, y)
            else:
                page.mouse.click(x, y)
            expect(dialog).to_be_hidden()
            expect(figure).to_be_focused()
            figure.tap() if touch else figure.click()
        page.set_viewport_size(original)
        if touch:
            dialog.get_by_role("button", name="Close figure" if english else "关闭原图").tap()
        else:
            page.keyboard.press("Escape")
        expect(dialog).to_be_hidden()
        expect(figure).to_be_focused()
    column = page.locator("#tab-column")
    column.click()
    check_feature_typography(page)
    expect(check_feature_dates(page)).to_have_attribute("datetime", modified_date(FEATURE_FILES[0]))
    expect(page.locator(".feature-tools time:visible")).to_have_count(0)
    archive = page.locator(".feature-archive")
    if archive.count():
        history_link = archive.locator("li a").first
        expect(history_link).to_be_hidden()
        archive.locator("summary").click()
        expect(history_link).to_be_visible()
        expect(history_link).to_have_attribute("href", re.compile(r".+\.html$"))
        history_date = archive.locator("li time:has(+ a)").first
        expect(history_date).to_be_visible()
        expect(history_date).to_have_attribute(
            "datetime", modified_date(history_link.get_attribute("href"))
        )
        assert history_date.bounding_box()["x"] < history_link.bounding_box()["x"]
        archive.locator("summary").click()
    feature = page.locator(".feature-content")
    sources = feature.locator("details.sourcebook, details.sources")
    if sources.count():
        if sources.evaluate("element => element.open"):
            sources.locator("summary").first.scroll_into_view_if_needed()
        else:
            sources.locator("summary").first.click()
    else:
        feature.locator('a[data-fragment="source"]').click()
        expect(feature.locator("#source")).to_be_in_viewport()
    expect(top).to_be_visible()
    expect(top).to_have_accessible_name("Back to top" if english else "回到顶部")
    if touch:
        top.tap()
    else:
        top.focus()
        page.keyboard.press("Enter")
    page.wait_for_function("scrollY === 0")
    expect(top).to_be_hidden()
    expect(column).to_be_focused()
    assert page.url.endswith("#column")
    if sources.count():
        expect(sources).to_have_js_property("open", True)
    page.locator("#tab-tech").click()
    expect(page.locator("#tech")).to_be_visible()
    guide = page.frame_locator(".tech-frame")
    expect(guide.locator("h1")).to_contain_text("详解 Transformer 推理")
    check_feature_typography(guide)
    expect(guide.locator(".feature-revision time").first).to_have_attribute(
        "datetime", modified_date(TECH_GUIDES[0])
    )
    expect(guide.locator("figure img")).to_have_count(19)
    expect(guide.locator("figure img[src$='.gif']")).to_have_count(2)
    expect(guide.locator("main h4")).to_have_count(7)
    if touch:
        guide.locator(".compact summary").click()
    guide.locator("nav a[href='#bounds']:visible").click()
    expect(guide.locator("#bounds")).to_be_in_viewport()
    guide.locator("details.answer summary").first.click()
    expect(guide.locator("details.answer .katex-display").first).to_be_visible()
    guide.locator("#fig2 .zoom").click()
    expect(guide.locator("dialog")).to_be_visible()
    guide.locator("dialog .close").click()
    expect(page.locator(".tech-tools .permalink")).to_have_attribute("href", TECH_GUIDES[0])
    history = page.locator(".tech-archive")
    history.locator("summary").click()
    expect(history.locator("li a").first).to_have_attribute("href", TECH_GUIDES[1])
    expect(history.locator("time").first).to_have_attribute(
        "datetime", modified_date(TECH_GUIDES[1])
    )
    history.locator("summary").click()
    assert guide.locator("html").evaluate("el => el.scrollWidth === innerWidth")
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    page.locator("#tab-daily").click()
    expect(card).to_have_js_property("open", True)
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")


if __name__ == "__main__":
    with TemporaryDirectory() as directory, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        check_standalone_features(browser)
        if len(sys.argv) > 1:
            url = sys.argv[1]
        else:
            output = Path(directory) / "examples"
            html = render(output, json.loads(BASELINE.read_bytes()))
            url = (output / "index.html").as_uri()
            check_refresh(browser, html.decode())
        for width, english in ((320, False), (390, True), (1280, True)):
            touch = width < 500
            page = browser.new_page(
                viewport={"width": width, "height": 800},
                has_touch=touch,
                is_mobile=touch,
                reduced_motion="reduce" if english else "no-preference",
            )
            check(page, url, touch=touch, english=english)
            page.close()
            print(f"Passed rolling homepage at {width}px", flush=True)
        browser.close()
