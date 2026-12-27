"""Browser contract smoke tests. No network: all requests intercepted, including local assets."""
import json
import mimetypes
import os
from urllib.parse import urlsplit

import pytest
from test_publication_deliverables import EDITOR, snapshot

pw = pytest.importorskip("playwright.sync_api")
BASE = "http://operator.test"
REV = "/api/projects/gear/revisions/rev-1"


@pytest.fixture(scope="module")
def browser():
    with pw.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(executable_path=os.environ.get("STARK_TEST_BROWSER") or None,
                    args=["--use-angle=swiftshader","--enable-unsafe-swiftshader"])
        except pw.Error as e:
            pytest.skip(f"no browser: {str(e).splitlines()[0]}")
        yield browser
        browser.close()


def fixture_page(browser, wrong_revision=False, broken_geometry=False):
    p, glb = snapshot()
    if wrong_revision:
        p["publication"]["revision"]="another"
    p["hints"]["en"] = {}
    page = browser.new_page(viewport={"width":768,"height":1024})
    reads, errors = [], []
    page.on("pageerror", lambda e:errors.append(str(e)))
    def route(r):
        loc = urlsplit(r.request.url)
        reads.append((r.request.method,loc.netloc,loc.path))
        if loc.netloc != "operator.test" or r.request.method != "GET":
            r.abort()
        elif loc.path == REV:
            r.fulfill(content_type="application/json",body=json.dumps(p))
        elif loc.path == REV+"/model.glb":
            r.fulfill(content_type="model/gltf-binary",body=glb if not broken_geometry else b"invalid")
        elif loc.path.startswith("/api"):
            r.fulfill(status=404,body="unavailable")
        else:
            path=(EDITOR / loc.path.lstrip("/")).resolve()
            if path.is_relative_to(EDITOR) and path.is_file():
                r.fulfill(content_type=mimetypes.guess_type(path)[0] or "application/octet-stream",body=path.read_bytes())
            else:
                r.fulfill(status=404,body="not found")
    page.route("**/*",route)
    return page, p, reads, errors


def test_revision_navigation_and_geometry(browser):
    page,p,reads,errors = fixture_page(browser)
    try:
        page.goto(BASE+"/player.html?project=gear&revision=rev-1")
        page.wait_for_selector("#manual")
        assert page.locator("#project-title").text_content()==p["name"]
        page.wait_for_selector("#viewport canvas")
        page.wait_for_selector("#model-status",state="hidden")
        assert page.locator("#prev").is_disabled()
        page.keyboard.press("ArrowRight")
        assert page.locator("#step-title").text_content()==p["steps"][1]["title"]
        page.locator("#isolate").click()
        assert page.locator("#isolate").get_attribute("aria-pressed")=="true"
        page.locator("#language").select_option("en")
        assert "Русский" in page.locator("#hint-source").text_content()
        page.locator("#jump").select_option(str(len(p["steps"])-1))
        assert page.locator("#next").is_disabled()
        assert page.locator("#pdf").get_attribute("href")==REV+"/pdf"
        assert page.locator("#package").get_attribute("href")==REV+"/export"
        assert all(m=="GET" and host=="operator.test" for m,host,_ in reads)
        assert set(path for _,_,path in reads if path.startswith("/api")) == {REV, REV+"/model.glb"}
        assert not errors
    finally:
        page.close()


def test_mismatched_snapshot_refused(browser):
    page,_,reads,_=fixture_page(browser,wrong_revision=True)
    try:
        page.goto(BASE+"/player.html?project=gear&revision=rev-1")
        page.wait_for_selector("#status[role=alert]")
        assert not page.locator("#manual").is_visible()
        assert not any(path.endswith("/model.glb") for _,_,path in reads)
    finally:
        page.close()


def test_geometry_failure_keeps_text_and_export(browser):
    page,_,_,_=fixture_page(browser,broken_geometry=True)
    try:
        page.goto(BASE+"/player.html?project=gear&revision=rev-1")
        page.wait_for_function("document.querySelector('#model-status').textContent.includes('3D недоступно')")
        assert page.locator("#manual").is_visible()
        assert page.locator("#replay").is_disabled()
        page.locator("#next").click()
        assert "2" in page.locator("#position").text_content()
    finally:
        page.close()
