from ui_config import BASE_URL
from test_tracking import fixture
import tempfile, subprocess
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

with tempfile.TemporaryDirectory() as folder, sync_playwright() as pw:
    video = Path(folder)/"pool.mp4"
    raw = Path(folder)/"raw.mp4"
    fixture(raw)
    subprocess.run(["ffmpeg","-loglevel","error","-i",str(raw),"-vf","setpts=12*PTS","-fps_mode","passthrough",str(video)],check=True)
    browser = pw.chromium.launch(args=["--enable-unsafe-swiftshader"])
    page = browser.new_page(viewport={"width":1360, "height":940})
    page.set_default_timeout(10000)
    errors = []
    page.on("pageerror",lambda error:errors.append(str(error)))
    url = BASE_URL + '/?demo'
    page.goto(url)
    page.click("#upload")
    page.set_input_files("input[name=file]",video)
    page.fill("[name=race]","50")
    page.fill("[name=lane]","7")
    page.select_option("[name=retention]","keep")
    page.fill("[name=localName]","Test Racer")
    page.check("#form input[type=checkbox]")
    with page.expect_response("**/api/import", timeout=60000) as imported:
        page.click("#form .primary")
    assert imported.value.ok, imported.value.status
    expect(page.locator("#title")).to_contain_text("Test Racer", timeout=20000)
    for name,frame in [("Start",0),("Finish",48)]:
        page.click("#add")
        page.select_option("#form [name=type]",label=name)
        page.fill("#form [name=f]",str(frame))
        page.click("#form .primary")
    page.click('[data-jump="0"]')
    page.click("#paceToggle")
    page.click("#pacePanel summary")
    page.fill("#paceName","Other pool")
    page.fill("#paceTimes","25")
    page.click("#paceForm button:first-of-type")
    page.click("#pacePanel summary")
    page.click("#mapLane")
    expect(page.locator("#mapA")).to_be_hidden()
    page.click("#resetMapPoints")
    page.locator("#video").scroll_into_view_if_needed()
    rect=page.locator("#video").bounding_box()
    scale=min(rect["width"]/400,rect["height"]/240)
    for k,(x,y) in enumerate([(340,45),(50,85),(360,190),(45,144)]):
        expect(page.locator("#mapHint")).to_contain_text("Side 1" if k<2 else "Side 2")
        page.mouse.click(rect["x"]+rect["width"]/2+(x-200)*scale,rect["y"]+rect["height"]/2+(y-120)*scale)
        expect(page.locator("#overlay .laneSide")).to_have_count((k+1)//2)
    expect(page.locator("#overlay polygon")).to_have_count(1)
    page.click("#undoMap")
    expect(page.locator("#applyMap")).to_be_disabled()
    expect(page.locator("#overlay .laneSide")).to_have_count(1)
    page.mouse.click(rect["x"]+rect["width"]/2+(45-200)*scale,rect["y"]+rect["height"]/2+(144-120)*scale)
    page.click("#applyMap")
    expect(page.locator(".referenceLine")).to_be_visible()
    expect(page.locator("#paceNote")).to_contain_text("Mapped lane")
    page.screenshot(path=".analysis/lane-map.png")
    page.set_viewport_size({"width":350,"height":800})
    assert page.evaluate("document.documentElement.scrollWidth")<=350
    # A server restart expires proxies. Force the fallback to re-index the saved
    # original and check that both the calibration and markers are usable.
    old_proxy=page.locator("#video").get_attribute("src")
    page.route("**"+old_proxy,lambda r:r.fulfill(status=404))
    video.unlink()
    page.reload()
    page.click("#raceFinder summary")
    page.fill("#findName","Test Racer")
    page.locator("#findResults button").first.click()
    expect(page.locator("#title")).to_contain_text("Test Racer")
    page.click("#paceToggle")
    expect(page.locator("#video")).not_to_have_attribute("src",old_proxy)
    page.select_option("#paceA","local:Other pool")
    expect(page.locator(".referenceLine")).to_be_visible()
    page.click('[data-jump="35"]')
    expect(page.locator(".referenceLine")).to_have_count(0)
    page.click('[data-tab="broadcast"]')
    page.on("dialog",lambda d:d.accept())
    page.locator("#filmRaces button",has_text="Remove").click()
    expect(page.locator("#filmRaces li")).to_have_count(0)
    page.wait_for_function('''async () => {
        const db=await new Promise(resolve=>{const r=indexedDB.open("sv-local-films");r.onsuccess=()=>resolve(r.result)})
        const counts=await Promise.all(["files","reviews"].map(store=>new Promise(resolve=>{
          const r=db.transaction(store).objectStore(store).count();r.onsuccess=()=>resolve(r.result)
        })))
        db.close()
        return counts.every(n=>n===0)
    }''')
    assert not errors,errors
    browser.close()
