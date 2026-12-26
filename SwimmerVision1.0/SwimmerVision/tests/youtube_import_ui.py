"""Offline linked review exercise: intercept every request, including the player and modules."""
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "https://review.test"
PAGE = """
<!doctype html><meta charset="utf-8">
<link rel="stylesheet" href="/style.css"><link rel="stylesheet" href="/race-search.css">
<section id="onlineReview"></section>
<script type="module">
import { linkedReview } from './linked-review.js'
import { restoreFilm } from './local-films.js'
window.YT = { Player:class {
  constructor(frame,{events}) {
    events.onReady({target:{getCurrentTime:()=>42.125,pauseVideo(){},seekTo(){}}})
  }
}}
const race = {id:'saved-link', title:'Test final', url:'https://youtu.be/-BcdEFgHi_0?t=1m35s'}
const person = {id:'swimmer', name:'Test Swimmer', races:[race]}
const library = {
  people:()=>[person],
  keep:(name,entry)=>{window.kept = entry},
  saveTiming:(p,r,timing)=>{person.races = [{...race,timing}]}
}
window.calls = []
window.restored = () => restoreFilm(race.id)
const analysis = {
  post:async (path,request)=>{
    calls.push({path,request})
    if (calls.length === 1) throw Error('Video unavailable')
    return {url:'/media/'+'a'.repeat(32), key:'a'.repeat(32), cuts:[1], frames:[{t:0},{t:.04}]}
  },
  openRace:data=>{window.opened = data}, toast:message=>{window.message = message}
}
linkedReview(library, person, race, {event:'SCM-F-200-BREASTSTROKE', course:25, lane:0},
  ()=>{}, ()=>{window.localClicked=true}, analysis)
</script>
"""


def offline(route):
    url = urlsplit(route.request.url)
    if url.hostname == "www.youtube-nocookie.com":
        return route.fulfill(content_type="text/html", body="Offline player")
    if url.hostname != "review.test":
        return route.abort()
    if url.path == "/":
        return route.fulfill(content_type="text/html", body=PAGE)
    if url.path.startswith("/media/"):
        return route.fulfill(content_type="video/mp4", body=b"stub media")
    if url.path in {"/style.css", "/race-search.css", "/linked-review.js", "/film-links.js", "/local-films.js"}:
        return route.fulfill(path=ROOT / url.path[1:])
    return route.abort()


with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    page = browser.new_page(viewport={"width": 320, "height": 800}, service_workers="block")
    page.set_default_timeout(5000)
    page.route("**/*", offline)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(ORIGIN)
    form = page.locator("#linkedImport")
    expect(form.locator("[name=start]")).to_have_value("95")
    expect(form.locator("[name=lane]")).to_have_value("0")
    assert page.evaluate("document.documentElement.scrollWidth") <= 320
    page.click("#linkedLocal")
    assert page.evaluate("window.localClicked")
    page.click("#useFilmTime")
    expect(form.locator("[name=start]")).to_have_value("42.13")
    submit = form.locator("button[type=submit]")
    submit.click()
    assert page.evaluate("calls.length") == 0
    form.locator("[name=permission]").check()
    form.locator("[name=duration]").fill("180")
    submit.click()
    expect(page.locator("#importStatus")).to_have_text("Video unavailable")
    assert page.evaluate("calls[0]") == {
        "path": "youtube", "request": dict(videoId="-BcdEFgHi_0", start=42.13, duration=180, permission=True)
    }
    page.locator("#filmMarks button").first.click()
    form.locator("[name=keep]").check()
    submit.click()
    page.wait_for_function("!!window.opened")
    data = page.evaluate("opened")
    assert data["filmId"] == "saved-link" and data["athlete"] == "Test Swimmer"
    assert data["division"] == "F" and data["course"] == 25 and data["race"] == 200
    assert data["stroke"] == "Breaststroke" and data["lane"] == 0
    assert data["events"] == [dict(f=1, type="Cut", source="Auto · review")]
    assert page.evaluate("kept.timing.marks[0]") == 42.13
    assert data["kept"] and page.evaluate("restored()")["data"] == data
    assert not errors, errors
    browser.close()
