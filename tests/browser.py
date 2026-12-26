"""Opt-in demo check on a running local server."""

import os

from playwright.sync_api import expect, sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(channel=os.getenv("BROWSER_CHANNEL"))
    for width, height in [(1280, 800), (390, 844)]:
        page = browser.new_page(viewport={"width": width, "height": height})
        if width == 390:
            page.route("https://tile.openstreetmap.org/**", lambda route: route.abort())
        page.goto(os.getenv("TEST_URL","http://127.0.0.1:8000/"))
        expect(page.locator("#health")).to_have_text("Online")
        page.click("#start")
        for role in ("Customer", "Rider", "Restaurant"):
            page.get_by_role("button", name=role).click()
            expect(page.locator("#notice")).to_contain_text(role + " verified")
        page.get_by_role("button", name="Customer").click()
        page.click("#place")
        expect(page.locator("#eta")).to_have_text("Awaiting payment")
        page.get_by_role("button", name="Simulate payment").click()
        expect(page.locator("article p")).to_have_text("PLACED · Paid")
        expect(page.locator("#eta")).to_have_text("Awaiting restaurant")
        page.get_by_role("button", name="Restaurant").click()
        page.get_by_role("button", name="Accept order").click()
        expect(page.locator("#eta")).to_have_text("Preparing your order")
        page.get_by_role("button", name="Mark ready").click()
        expect(page.locator("#eta")).to_have_text("Waiting for rider")
        expect(page.locator("article p")).to_have_text("READY · Paid")
        page.get_by_role("button", name="Customer").click()
        expect(page.locator("article p")).to_have_text("READY · Paid")
        page.get_by_role("button", name="Rider").click()
        if width == 1280 and os.getenv("TEST_OFFER_EXPIRY"):
            first = page.locator("[data-expiry]")
            expect(first).to_be_visible(timeout=10000)
            expiry = first.get_attribute("data-expiry")
            page.wait_for_function(
                """old => {
                const timer=document.querySelector('[data-expiry]');
                return timer && Number(timer.dataset.expiry)>Number(old);
            }""",
                arg=expiry,
                timeout=43000,
            )
        page.get_by_role("button", name="Accept offer").click(timeout=10000)
        expect(page.locator("#riderPin")).to_be_visible()
        expect(page.locator("#eta")).to_contain_text("min")
        page.get_by_text("Where is my order?", exact=True).click()
        expect(page.locator("#answer")).to_contain_text("READY")
        page.get_by_role("button", name="Confirm pickup").click()
        expect(page.locator("#timeline .done").last).to_have_text("Picked up")
        expect(page.locator("#answer")).to_be_empty()
        if width == 1280:
            # Break the SSE connection, then verify re-subscription to the same order.
            page.context.set_offline(True)
            try:
                expect(page.locator("#connection")).to_have_text(
                    "Reconnecting…", timeout=5000
                )
                expect(page.locator("#riderPin")).to_be_hidden()
                expect(page.locator("#eta")).to_have_text("Live estimate unavailable")
            finally:
                page.context.set_offline(False)
            expect(page.locator("#connection")).to_have_text("Live", timeout=10000)
            expect(page.locator("#riderPin")).to_be_visible()
        # Hold a dashboard poll open while the rider confirms delivery.
        deliver = page.get_by_role("button", name="Mark delivered")
        expect(deliver).to_be_visible()
        page.evaluate("""() => {
            const original = window.fetch;
            window.fetch = (url, options) => {
                if (String(url).endsWith('/dashboard')) {
                    window.fetch = original;
                    return new Promise(resolve => {
                        window.resumePoll = () => resolve(original(url, options));
                    });
                }
                return original(url, options);
            };
        }""")
        page.wait_for_function("() => Boolean(window.resumePoll)")
        try:
            with page.expect_request("**/orders/*/status", timeout=5000):
                deliver.click()
        finally:
            page.evaluate("window.resumePoll()")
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
