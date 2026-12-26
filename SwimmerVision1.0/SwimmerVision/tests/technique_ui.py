from ui_config import BASE_URL
import subprocess
from pathlib import Path
from playwright.sync_api import sync_playwright
with sync_playwright() as pw:
    b=pw.chromium.launch(args=['--enable-unsafe-swiftshader'])
    page=b.new_page(viewport=dict(width=1120,height=920))
    errors=[]
    page.on('pageerror',lambda error:errors.append(str(error)))
    page.on('console',lambda m: print(m.text[:250]) if m.type=='error' else None)
    page.set_default_timeout(12000)
    page.goto(BASE_URL + '/atlas.html')
    page.wait_for_selector('#dist0')
    page.click('#techniqueLink')
    page.wait_for_function('document.querySelector("#info").textContent.length>0')
    assert page.input_value('#stroke')=='Medley'
    assert page.input_value('#distance')=='200'
    assert page.input_value('#course')=='25'
    page.select_option('#pacePlan','build')
    assert page.locator('#laps button').first.inner_text() != page.locator('#laps button').last.inner_text()
    page.select_option('#stroke','Breaststroke')
    page.select_option('#distance','50')
    page.click('#surface')
    page.wait_for_timeout(400)
    page.screenshot(path='.analysis/technique.png')
    page.click('#wall')
    assert 'Length 2' in page.inner_text('#info')
    page.click('#surface')
    page.select_option('#camera','Overhead')
    page.check('#bones')
    page.click('#step')
    page.locator('#stage').screenshot(path='.analysis/tech-above.png')
    page.click('#play')
    page.wait_for_timeout(500)
    page.click('#play')
    with page.expect_download(timeout=45000) as saved:
        page.click('#save')
    saved.value.save_as('.analysis/simulation.glb')
    subprocess.run(['node', 'tests/validate_studio.js'], check=True)
    page.set_viewport_size(dict(width=390,height=844))
    page.wait_for_timeout(300)
    assert page.evaluate('document.body.scrollWidth')<=390
    assert not errors,errors
    print(page.inner_text('#message'))
    b.close()
