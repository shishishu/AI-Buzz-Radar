"""Exercise the public reading flow on the generated rolling homepage."""

import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def check(page, url, *, touch, english):
    page.goto(url + ("?lang=en#daily" if english else "#daily"))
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
        if touch:
            dialog.get_by_role("button", name="Close figure" if english else "关闭原图").tap()
        else:
            page.keyboard.press("Escape")
        expect(dialog).to_be_hidden()
        expect(figure).to_be_focused()
    column = page.locator("#tab-column")
    column.click()
    sources = page.locator(".sourcebook")
    sources.locator("summary").first.click()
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
    expect(sources).to_have_js_property("open", True)
    page.locator("#tab-daily").click()
    expect(card).to_have_js_property("open", True)
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")


if __name__ == "__main__":
    home = Path(__file__).resolve().parents[2] / "examples/index.html"
    url = sys.argv[1] if len(sys.argv) > 1 else home.as_uri()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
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
