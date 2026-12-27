"""Software-first editor acceptance on the real local API (optional Chromium)."""
from test_editor_ui import browser, hub, server  # noqa: F401


def test_revision_workflow_without_headset(browser, server, proj):
    with browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce") as context:
        page = context.new_page()
        errors, requests = [], []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda req: requests.append(req.url))
        # Ordinary laptops without a WebGL renderer can still author text;
        # the fallback is explicit and never pretends geometry was shown.
        page.add_init_script("""const get = HTMLCanvasElement.prototype.getContext;
            HTMLCanvasElement.prototype.getContext = function(type,...args) {
              return type.includes('webgl') ? null : get.call(this,type,...args); };""")
        page.goto(f"{server}/#p={proj['id']}")
        page.wait_for_selector("#publishBtn")
        assert not page.locator("#glassesBtn").is_visible()
        assert "3D-вид недоступен" in page.locator("#viewer").inner_text()
        page.click("#historyBtn")
        page.get_by_text("Версий пока нет.", exact=False).wait_for()
        page.click("#historyDlg [data-close]")

        page.click("[data-do=path]")
        page.fill("[name=points]", "0 85 0")
        page.click("#askOk")
        page.locator("[data-do=reviewed]").wait_for()
        page.click("#publishBtn")
        page.get_by_text("Публикация заблокирована.", exact=False).wait_for()
        assert not [u for u in requests if u.endswith("/publish")]
        page.click("[data-do=reviewed]")
        page.fill("[name=reviewer]", "Проверяющий")
        page.fill("[name=reason]", "Сверено с контрольным чертежом учебной сборки.")
        page.click("#askOk")
        page.locator("[data-do=reopen]").wait_for()
        page.click("#publishBtn")
        page.fill("[name=label]", "Ревизия стенда 1")
        page.fill("[name=approved_by]", "Технолог")
        page.click("#askOk")
        page.locator("#historyDlg .revision").wait_for()
        link = page.get_by_role("link", name="Открыть инструкцию")
        assert f"project={proj['id']}&revision=" in link.get_attribute("href")
        assert page.locator("#revisionList").get_by_role("link", name="PDF").count() == 1
        page.click("#historyDlg [data-close]")
        page.click("#projectBtn")
        page.click("#diagnosticsBtn")
        assert "Уникальных форм" in page.locator("#reportBody").inner_text()
        assert not any(u.endswith("/api/link") for u in requests)
        assert not errors
