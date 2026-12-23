"""Opt-in demo check on a running local server."""

import os

from playwright.sync_api import expect, sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(channel=os.getenv("BROWSER_CHANNEL"))
    for width, height in [(1280, 800), (390, 844)]:
        page = browser.new_page(viewport={"width": width, "height": height})
        if width == 390:
            page.route("https://tile.openstreetmap.org/**", lambda route: route.abort())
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
        expect(page.locator("#riderPin")).to_be_visible()
        expect(page.locator("#eta")).to_contain_text("min")
        page.get_by_text("Where is my order?", exact=True).click()
        expect(page.locator("#answer")).to_contain_text("READY")
        page.get_by_role("button", name="Confirm pickup").click()
        expect(page.locator("#timeline .done").last).to_have_text("Picked up")
        page.get_by_role("button", name="Mark delivered").click()
        expect(page.locator("#feedback")).to_contain_text("Delivery complete")
        page.get_by_role("button", name="Customer").click()
        expect(page.locator("article p")).to_have_text("DELIVERED · Paid")
        expect(page.locator("#eta")).to_have_text("Delivered")
        page.get_by_text("Why is it late?", exact=True).click()
        expect(page.locator("#answer")).to_contain_text("DELIVERED")
        if width == 390:
            expect(page.locator("#mapNote")).to_contain_text("unavailable")
        page.locator("#ops summary").click()
        page.locator("#adminToken").fill("invalid")
        page.get_by_text("View analytics").click()
        expect(page.locator("#adminNotice")).to_contain_text("Invalid")
        if token := os.getenv("TEST_ADMIN_TOKEN"):
            page.locator("#adminToken").fill(token)
            page.get_by_text("View analytics").click()
            expect(page.locator("#adminNotice")).to_contain_text("Snapshot")
            expect(page.locator("#metrics")).to_contain_text("Available riders")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.click("#reset")
        expect(page.locator("#start")).to_be_enabled()
        page.close()
        print("Passed", width)
    browser.close()
