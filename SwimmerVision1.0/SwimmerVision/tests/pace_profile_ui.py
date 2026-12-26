"""Exercise the pace panel and localStorage offline, without the app server or a video decoder."""
import re
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
HTML = re.sub(r'<script.*?</script>', '', (ROOT / 'index.html').read_text(encoding='utf-8'))
BOOT = """
async () => {
  const { linePanel } = await import('./line-panel.js')
  const { nationals } = await import('./nationals.js')
  const { compute } = await import('./metrics.js')
  const s = nationals()
  s.poolViews = []
  let frame = 2155
  const paint = () => {
    document.querySelector('#stage').dataset.frame = frame
    document.querySelector('#overlay').innerHTML = panel.render(frame, 562.5, false)
  }
  window.seekPace = i => { frame = i; paint() }
  const panel = linePanel(paint, seekPace, () => [], () => frame, () => {})
  panel.update(s, compute(s))
  document.querySelector('#paceStyle').value = 'guide'
  document.querySelector('#paceToggle').click()
}
"""


def serve(route):
    path = urlsplit(route.request.url).path.strip('/')
    if not path:
        return route.fulfill(content_type='text/html', body=HTML)
    if path.startswith('atlas/'):
        return route.fulfill(json='offline' if path == 'atlas/latest.json' else {})
    if Path(path).name == path and path.endswith(('.js', '.json')):
        text = (ROOT / path).read_text(encoding='utf-8')
        # The app normally lets Vite handle the CSS import.
        text = text.replace("import './line-panel.css'", '')
        mime = 'application/json' if path.endswith('.json') else 'text/javascript'
        return route.fulfill(content_type=mime, body=text)
    route.abort()


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_page(offline=True, viewport={'width': 1280, 'height': 900})
    page.route('**/*', serve)
    page.set_default_timeout(4000)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    for reload in [False, True]:
        page.goto('http://pace.invalid/')
        for css in ['style.css', 'line-panel.css', 'coach.css']:
            page.add_style_tag(path=str(ROOT / css))
        page.evaluate(BOOT)
        rows = page.locator('#paceLive > div')
        expect(rows.nth(0)).to_contain_text('91.42 m')
        expect(rows.nth(0)).to_contain_text('0.96 m/s')
        if not reload:
            page.click('#pacePanel summary')
            page.fill('#paceName', 'Recorded')
            page.click('#saveVideoTime')
        page.select_option('#paceA', 'local:Recorded')
        expect(rows.nth(1)).to_have_attribute('data-source', 'rope')
        expect(page.locator('#paceReadout')).to_contain_text('level')
        expect(page.locator('#overlay .referenceLine')).to_have_count(1)
        if not reload:
            page.fill('#paceName', 'Wall splits')
            page.fill('#paceTimes', '32 69 107 146')
            page.click('#paceForm button:first-of-type')
        else:
            page.select_option('#paceB', 'local:Wall splits')
        expect(rows.nth(2)).to_contain_text('Split only')
        page.evaluate('seekPace(2165)')
        expect(rows.nth(1)).to_have_attribute('data-source', 'gap')
        page.evaluate('seekPace(2348)')
        expect(rows.nth(1)).to_contain_text('100.00 m')
        page.evaluate('seekPace(4551)')
        expect(page.locator('#paceReadout')).to_contain_text('B 0.5 m ahead')
        page.set_viewport_size({'width': 350, 'height': 810})
        assert page.locator('#paceLive').evaluate('e => e.scrollWidth <= e.clientWidth')
        page.click('#paceClear')
        expect(page.locator('#paceStrip')).to_be_hidden()
        expect(rows.nth(1)).to_be_hidden()
        expect(rows.nth(0)).to_be_visible()
    assert not errors, errors
    browser.close()
