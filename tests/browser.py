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
        page.get_by_role("button", name="Customer").click()
        page.click("#place")
        page.get_by_role("button", name="Simulate payment").click()
        expect(page.locator("article p")).to_have_text("PLACED · Paid")
        page.get_by_role("button", name="Restaurant").click()
        page.get_by_role("button", name="Accept order").click()
        page.get_by_role("button", name="Mark ready").click()
        expect(page.locator("article p")).to_have_text("READY · Paid")
        page.get_by_role("button", name="Customer").click()
        expect(page.locator("article p")).to_have_text("READY · Paid")
        page.get_by_role("button", name="Rider").click()
        page.get_by_role("button", name="Accept offer").click(timeout=10000)
        page.get_by_role("button", name="Confirm pickup").click()
        page.get_by_role("button", name="Mark delivered").click()
        expect(page.locator("#feedback")).to_contain_text("Delivery complete")
        page.get_by_role("button", name="Customer").click()
        expect(page.locator("article p")).to_have_text("DELIVERED · Paid")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.click("#reset")
        expect(page.locator("#start")).to_be_enabled()
        page.close()
        print("Passed", width)
    browser.close()
