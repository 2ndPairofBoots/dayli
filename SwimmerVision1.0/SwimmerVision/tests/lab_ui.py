from ui_config import BASE_URL
from playwright.sync_api import sync_playwright
with sync_playwright() as pw:
    browser=pw.chromium.launch(args=['--enable-unsafe-swiftshader'])
    p=browser.new_page(viewport={'width':1300,'height':950})
    p.set_default_timeout(12000)
    errors=[]
    p.on('pageerror',lambda e:errors.append(str(e)))
    p.goto(BASE_URL + '/strokes.html')
    p.wait_for_timeout(1500)
    print(errors,p.inner_text('#notice'),p.inner_text('#angles'),flush=True)
    p.wait_for_selector('#still[data-frame="2496"]')
    p.wait_for_selector('#finalists select')
    assert p.locator('#finalists option').count()==6
    assert '14/24' in p.inner_text('#agreement') and '24/24 refined' in p.inner_text('#agreement')
    assert p.inner_text('#jointErrors').count('px') == 6
    p.locator('#pair').screenshot(path='.analysis/pair.png')
    p.locator('section').last.screenshot(path='.analysis/model.png')
    p.uncheck('#refine')
    assert 'L wrist —' in p.inner_text('#jointErrors')
    p.select_option('#pick','2493')
    p.wait_for_selector('#still[data-frame="2493"]')
    assert 'disagrees' in p.inner_text('#caution')
    p.locator('#pair button').first.click()
    p.wait_for_selector('#pair canvas[data-frame="2141"]')
    assert 'Leg spread' in p.locator('#pair output').first.inner_text()
    p.select_option('#pick','2531')
    p.wait_for_selector('#still[data-frame="2531"]')
    p.check('#body')
    p.click('#reset')
    p.locator('#pair select').first.select_option('4047')
    p.wait_for_selector('#pair canvas[data-frame="4058"]')
    assert not errors,errors
    browser.close()
