"""The visible pace line must not depend on opening an editor or picking a race."""
from playwright.sync_api import sync_playwright, expect
from ui_config import BASE_URL

with sync_playwright() as pw:
    b = pw.chromium.launch(args=['--enable-unsafe-swiftshader'])
    page = b.new_page(viewport={'width':1350,'height':920})
    page.set_default_timeout(15000)
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    line = page.locator('#source canvas.autoLine')
    def visit(frame):
        page.goto(f'{BASE_URL}/?frame={frame}')
        page.wait_for_function('''f => {
          const video=document.querySelector('#video')
          return video.readyState>=2 && !video.seeking && Math.abs(video.currentTime*30-f)<.1
        }''',arg=frame)
        expect(page.locator('#pacePanel')).to_be_hidden()
        expect(page.locator('#paceA')).to_have_value('')
        expect(page.locator('#paceProgress')).to_be_visible()

    visit(1900)
    expect(line).to_have_attribute('data-source','cap')
    expect(page.locator('#paceNow')).to_contain_text('avg')
    assert line.evaluate('''c=>{
      const pixels=c.getContext('2d').getImageData(0,0,c.width,c.height).data
      return pixels.filter((x,i)=>i%4===3 && x>200).length>800
    }''')
    page.locator('#source').screenshot(path='.analysis/pace-cropped.png')
    page.click('#autoPace')
    expect(line).to_have_count(0)
    expect(page.locator('#paceProgress')).to_be_hidden()
    page.click('#autoPace')
    expect(line).to_be_visible()
    page.click('#paceToggle')
    page.click('#pacePanel summary')
    page.fill('#paceName','Near pace')
    page.fill('#paceTimes','32 69 107 146')
    page.click('#paceForm button:first-of-type')
    page.select_option('#paceStyle','guide')
    expect(page.locator('#overlay .referenceLine')).to_be_visible()
    expect(page.locator('#paceNote')).to_contain_text('adjacent rope marks')
    visit(2155)
    expect(line).to_have_attribute('data-source','scale')
    expect(page.locator('#paceNow')).to_contain_text('0.96 m/s')
    page.click('#play')
    page.wait_for_function("Number(document.querySelector('#stage').dataset.frame)>2165")
    page.click('#play')
    visit(820)
    expect(line).to_have_count(0)
    expect(page.locator('#paceNow')).to_contain_text('avg')
    page.set_viewport_size({'width':350,'height':800})
    visit(4047)
    expect(line).to_have_attribute('data-source','split')
    page.locator('#source').screenshot(path='.analysis/pace-cropped-mobile.png')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert not errors, errors
    b.close()
