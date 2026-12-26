"""Integrated breaststroke desk and offline wall check on the matched recording."""
from pathlib import Path

from playwright.sync_api import sync_playwright, expect
from ui_config import BASE_URL

with sync_playwright() as pw:
    browser = pw.chromium.launch(args=["--enable-unsafe-swiftshader"])
    page = browser.new_page(viewport={"width": 1280, "height": 980})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(BASE_URL + "/technique.html?stroke=BREASTSTROKE&course=LCM&distance=200")
    expect(page.locator("#finalists select")).to_be_visible()
    expect(page.locator("#cycleNow")).to_contain_text("Cycle")
    expect(page.locator("#finalists")).to_contain_text("32.24")
    page.click("#wall")
    expect(page.locator("#finalists")).to_contain_text("35.24")
    expect(page.locator("#wallLeft")).to_have_text("50.00 m")
    expect(page.locator("#cycleNow")).to_contain_text("0.0 / 8 m")
    page.click("#surface")
    expect(page.locator("#cycleNow")).to_contain_text("Cycle 1/")
    page.screenshot(path=".analysis/breaststroke-studio.png")
    page.set_viewport_size({"width": 320, "height": 800})
    assert page.evaluate("document.documentElement.scrollWidth") <= 320
    page.select_option("#course", "25")
    expect(page.locator("#finalists")).to_be_hidden()
    page.goto(BASE_URL + "/?frame=1260")
    page.wait_for_function("video.readyState >= 2 && !video.seeking && Math.abs(video.currentTime-42)<.035")
    page.add_script_tag(content=Path("frame-wall.js").read_text(encoding="utf-8").replace("export function", "function"))
    wall = page.evaluate("pausedWall(document.querySelector('#video'),42)")
    print("Local frame detector:", wall, flush=True)
    assert wall["wall"] == "right" and wall["ropes"] >= 4
    assert not page.evaluate("pausedWall(document.querySelector('#video'),41)")
    page.click("#paceToggle")
    page.click("#mapLane")
    page.click("#followSwimmer")
    expect(page.locator("#mapTools")).to_be_hidden()
    expect(page.locator("#calibration")).to_be_visible()
    assert not errors, errors
    browser.close()
