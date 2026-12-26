"""Exercise the cap-to-lane workflow using a generated video with two swimmers."""
from pathlib import Path
import tempfile

import cv2 as cv
import numpy as np
from playwright.sync_api import expect, sync_playwright

from ui_config import BASE_URL


with tempfile.TemporaryDirectory() as folder, sync_playwright() as pw:
    path = Path(folder) / "lanes.mp4"
    writer = cv.VideoWriter(str(path), cv.VideoWriter_fourcc(*"mp4v"), 25, (640, 360))
    for i in range(25):
        frame = np.full((360, 640, 3), (185, 125, 35), dtype=np.uint8)
        for y in range(50, 300, 50):
            cv.line(frame, (0, y), (639, y), (155, 51, 17), 4)
        for y in (125, 175):
            cv.circle(frame, (320+i, y), 10, (5, 26, 238), -1)
            cv.line(frame, (318+i, y-5), (323+i, y+4), (255, 238, 210), 2)
        writer.write(frame)
    writer.release()
    browser = pw.chromium.launch(args=["--enable-unsafe-swiftshader"])
    page = browser.new_page(viewport={"width": 1360, "height": 900})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(BASE_URL + "/?demo")
    page.click("#upload")
    lane = page.locator("#form [name=lane]")
    expect(lane).to_have_value("")
    page.set_input_files("#form [name=file]", path)
    page.check("#form input[type=checkbox]")
    with page.expect_response("**/api/import", timeout=60000) as res:
        page.click("#form .primary")
    assert res.value.ok
    expect(page.locator("#details")).to_contain_text("Lane unassigned", timeout=20000)
    page.wait_for_function("document.querySelector('#video').videoWidth === 640")
    overlay = page.locator("#overlay")
    guide = overlay.locator(".swimmerLane polygon")

    def pick(y):
        overlay.scroll_into_view_if_needed()
        box = overlay.bounding_box()
        scale = min(box["width"]/640, box["height"]/360)
        page.mouse.click(box["x"] + box["width"]/2, box["y"] + box["height"]/2 + (y-180)*scale)

    def check_lane(y):
        expect(guide).to_have_count(1, timeout=15000)
        coords = guide.evaluate("p => Array.from(p.points, point => point.y * 360 / 562.5)")
        assert all(abs(a-b) < 6 for a,b in zip(coords, [y-25,y-25,y+25,y+25])), coords

    # No start, finish, wall or calibration. One cap click should launch the
    # tracker and draw a position line between the local pair of ropes.
    expect(page.locator("#autoPace")).to_have_text("Auto track")
    page.click("#autoPace")
    expect(page.locator("#calibration")).to_be_hidden()
    page.keyboard.press("Escape")
    expect(page.locator(".pickMsg")).to_be_hidden()
    page.click("#autoPace")
    with page.expect_response("**/api/track", timeout=60000) as auto:
        pick(125)
    assert auto.value.ok
    check_lane(125)
    expect(page.locator("#paceNow")).to_have_text("Cap position")
    expect(page.locator(".autoLine")).to_be_visible()
    expect(page.locator("#pacePanel")).to_be_hidden()
    page.click("#select")
    page.click("#again")
    pick(100)
    expect(page.locator("#laneStatus")).to_contain_text("Ropes unclear", timeout=15000)
    expect(guide).to_have_count(0)
    page.click("#again")
    pick(125)
    check_lane(125)
    pick(125)
    expect(page.locator("#laneStatus")).to_contain_text("manual distance landmarks")
    expect(guide).to_have_count(0)
    page.click("#again")
    pick(125)
    check_lane(125)
    page.select_option("#trackForm [name=medium]", label="Underwater")
    expect(guide).to_have_count(0)
    page.select_option("#trackForm [name=medium]", label="Above water")
    page.click("#again")
    expect(guide).to_have_count(0)
    pick(175)
    check_lane(175)
    page.uncheck("#trackForm [name=autoLane]")
    expect(guide).to_have_count(0)
    page.check("#trackForm [name=autoLane]")
    check_lane(175)
    with page.expect_response("**/api/track", timeout=60000) as track:
        page.click("#trackForm .primary")
    rows = track.value.json()
    assert rows[1].get("laneGuide") and all("d" not in row for row in rows)
    expect(page.locator("#details")).to_contain_text("Lane auto-mapped")
    page.click("#next")
    check_lane(175)
    page.click("#setup")
    lane.fill("7")
    page.click("#form .primary")
    expect(page.locator("#details")).to_contain_text("Lane 7")
    check_lane(175)
    page.set_viewport_size({"width": 360, "height": 820})
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    assert not errors, errors
    browser.close()
