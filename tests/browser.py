"""Opt-in demo check on a running local server."""

import os

from playwright.sync_api import expect, sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(channel=os.getenv("BROWSER_CHANNEL"))
    for width, height in [(1280, 800), (390, 844)]:
        page = browser.new_page(viewport={"width": width, "height": height})
        page.goto("http://127.0.0.1:8000/")
        expect(page.locator("#health")).to_have_text("Online")
        page.click("#start")
        for role in ("Customer", "Rider", "Restaurant"):
            page.get_by_role("button", name=role).click()
            expect(page.locator("#notice")).to_contain_text(role + " verified")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.click("#reset")
        expect(page.locator("#start")).to_be_enabled()
        page.close()
        print("Passed", width)
    browser.close()
