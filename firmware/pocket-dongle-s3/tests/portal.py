"""Exercise the embedded UI with a simulated dongle and Playwright Chromium."""

import json
from pathlib import Path

from playwright.sync_api import Route, sync_playwright

PAGE = Path(__file__).resolve().parents[1] / "main" / "setup.html"
ADDRESS = "AA:BB:CC:DD:EE:FF"


def exercise(browser, width, saved):
    page = browser.new_page(viewport={"width": width, "height": 860})
    page.set_default_timeout(4500)
    errors, writes, jobs = [], [], []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def handle(route: Route):
        request = route.request
        path = request.url.split("/")[-1]
        if not path:
            route.fulfill(path=PAGE, content_type="text/html")
            return
        if request.headers.get("x-openmarquee") != "TESTCODE":
            route.fulfill(status=403)
            return
        if path == "settings":
            route.fulfill(
                json={
                    "wifi_ssid": "Arcade" if saved else "",
                    "source": "usb",
                    "panel_address": ADDRESS if saved else "",
                    "ssh_port": 22,
                    "downloads": saved,
                    "scraper": saved,
                }
            )
        elif path == "status":
            route.fulfill(
                json={
                    "game": "Galaga",
                    "mister": "PLAYING",
                    "wifi": "PASS",
                    "panel": "Connected",
                    "art": "SD cache",
                    "version": "test",
                    "scraper": "Ready",
                    "sd": True,
                }
            )
        elif path == "wifi":
            route.fulfill(json=[{"ssid": "<b>test</b>", "rssi": -51, "open": False}])
        elif path == "panel":
            if request.method == "POST":
                jobs.append(json.loads(request.post_data))
            route.fulfill(
                json={
                    "job": "sent" if jobs[-1] else "scanned",
                    "devices": [{"name": "LED_BLE", "address": ADDRESS, "rssi": -65}],
                }
            )
        elif path == "save":
            writes.append(json.loads(request.post_data))
            route.fulfill(json={})
        else:
            route.fulfill(status=404)

    page.route("**/*", handle)
    page.goto("http://openmarquee.local/")
    page.fill("#code", "wrong")
    page.click("#gate button")
    page.wait_for_selector("#loginError")
    assert not page.is_visible("#dashboard")
    page.fill("#code", "testcode")
    page.click("#gate button")
    page.wait_for_selector("#settings")
    page.wait_for_function("document.querySelector('#game').textContent==='Galaga'")
    if width < 690:
        page.click("#live")
        assert page.is_visible("#game")
        page.click("#edit")
    if not saved:
        page.click("#ble")
        page.select_option("#devices", ADDRESS)
        page.click("#test")
        page.get_by_text("Panel acknowledged the test.").wait_for()
        assert jobs == [{}, {"address": ADDRESS}]
        page.click("#scan")
        page.select_option("#networks", "<b>test</b>")
        page.click("#save")
        page.wait_for_selector("#error")
        assert not writes
        page.fill("#wifi_password", "sample123")
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.click("#save")
    page.wait_for_selector("#done")
    expected = {"source": "usb", "panel_address": ADDRESS, "downloads": saved}
    if saved:
        expected.update(wifi_ssid="Arcade")
    else:
        expected.update(wifi_ssid="<b>test</b>", wifi_password="sample123")
    assert writes == [expected]
    assert not errors, errors
    page.close()


if __name__ == "__main__":
    with sync_playwright() as playwright:
        chromium = playwright.chromium.launch()
        exercise(chromium, 375, False)
        exercise(chromium, 1120, True)
        chromium.close()
    print("Passed mobile setup and desktop settings preservation.")
