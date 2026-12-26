from ui_config import BASE_URL
from test_tracking import fixture
import tempfile, subprocess
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

with tempfile.TemporaryDirectory() as folder, sync_playwright() as pw:
    video = Path(folder)/"pool.mp4"
    raw = Path(folder)/"raw.mp4"
    fixture(raw)
    subprocess.run(["ffmpeg","-loglevel","error","-i",str(raw),"-vf","tpad=stop_mode=clone:stop_duration=21","-fps_mode","passthrough",str(video)],check=True)
    browser = pw.chromium.launch(args=["--enable-unsafe-swiftshader"])
    page = browser.new_page(viewport={"width":1360, "height":940})
    page.set_default_timeout(20000)
    errors = []
    page.on("pageerror",lambda error:errors.append(str(error)))
    url = BASE_URL + '/?demo'
    page.goto(url)
    page.click("#upload")
    page.set_input_files("input[name=file]",video)
    page.fill("[name=race]","50")
    page.fill("[name=lane]","7")
    page.select_option("[name=retention]","keep")
    page.fill("[name=localName]","Camera Test")
    page.check("#form input[type=checkbox]")
    with page.expect_response("**/api/import", timeout=60000) as imported:
        page.click("#form .primary")
    assert imported.value.ok, imported.value.status
    expect(page.locator("#title")).to_contain_text("Camera Test", timeout=20000)
    # Calibration should work even before race timing is marked.
    expect(page.locator("#frame")).to_contain_text("0000")
    page.click("#paceToggle")
    page.click("#mapLane")
    page.click("#resetMapPoints")
    page.uncheck("#mapFixed")
    page.locator("#video").scroll_into_view_if_needed()
    rect=page.locator("#video").bounding_box()
    scale=min(rect["width"]/400,rect["height"]/240)
    for x,y in [(96,64),(320,64),(96,192),(320,192)]:
        page.mouse.click(rect["x"]+rect["width"]/2+(x-200)*scale,rect["y"]+rect["height"]/2+(y-120)*scale)
    page.click("#followCamera")
    page.wait_for_function("document.querySelector('#mapTools').hidden || !document.querySelector('#followCamera').disabled")
    assert not errors,errors
    expect(page.locator("#paceStatus")).to_contain_text("Tracked frames 0–34",timeout=1000)
    expect(page.locator("#overlay .scaleMark")).to_have_count(6)
    expect(page.locator("#paceNote")).to_contain_text("Tracked camera")
    def x_position():
        return page.locator(".scaleMark path").first.evaluate("e=>e.transform.baseVal[0].matrix.e")
    start=x_position()
    for _ in range(8):
        page.click("#next")
    assert abs(start-x_position()-20)<3
    page.click("#mapLane")
    page.click("#removeMap")
    expect(page.locator("#overlay .scaleMark")).to_have_count(0)
    assert not errors,errors
    browser.close()
