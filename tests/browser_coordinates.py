"""在临时站点库和无头 Chrome 中检查坐标界面。只向本机发送虚构 Key。"""
from contextlib import ExitStack
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from desktop import App, CoordinateWindow, Handler, LocalServer, LOOPBACK


def main():
    with ExitStack() as stack:
        home = Path(stack.enter_context(TemporaryDirectory()))
        srv = stack.enter_context(LocalServer((LOOPBACK, 0), Handler))
        srv.host = "%s:%s" % srv.server_address
        srv.app = app = App(home)
        stack.callback(app.jobs.shutdown)
        fake = "Z12Key34" * 4

        def lookup(key, station, city):
            if key != fake:
                raise ValueError("高德查询失败（10001），Key 无效或已过期。")
            item = dict(name=station['name'], address=city+station['address'],
                        longitude=120.893037, latitude=31.967730, reason="模拟地址核对",
                        entrance={"longitude":120.893, "latitude":31.967})
            return dict(status="matched", candidates=[item])

        mock = stack.enter_context(patch("amap_service.amap_lookup.lookup", side_effect=lookup))
        stack.enter_context(patch("http.client.HTTPSConnection", side_effect=AssertionError("不能联网")))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        stack.callback(srv.shutdown)
        pw = stack.enter_context(sync_playwright())
        browser = pw.chromium.launch(headless=True, executable_path=os.getenv(
            "TEST_CHROME", r"C:\Program Files\Google\Chrome\Application\chrome.exe"))
        stack.callback(browser.close)
        page = browser.new_page(viewport={"width":1250,"height":830})
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.set_default_timeout(5000)
        url = "http://"+srv.host+"/"
        page.goto(url, wait_until="networkidle")
        q = page.locator
        q('[data-page=library]').click()
        q('[data-action=coordinates]').click()
        expect(q("#count")).to_have_text("2")
        expect(q("#secret")).to_have_attribute("type", "password")
        if os.getenv("UI_SHOTS"):
            page.screenshot(path=str(ROOT/".qa"/"amap-setup.png"))
        q("#secret").fill("short")
        q("#query").click()
        expect(q("#message")).to_contain_text("32 位")
        mock.assert_not_called()
        q("#secret").fill(fake)
        q("#query").click()
        expect(q("#match")).to_have_text("匹配一致")
        expect(q("#secret")).to_have_value("")
        expect(q("#entry")).to_be_hidden()
        expect(q(".candidate a")).to_have_count(2)
        assert fake not in page.content()
        assert fake not in page.evaluate("JSON.stringify([localStorage,sessionStorage])")
        if os.getenv("UI_SHOTS"):
            page.screenshot(path=str(ROOT/".qa"/"amap-result.png"))
        q("#change").click()
        q("#secret").fill("X"*32)
        q("#query").click()
        expect(q("#message")).to_contain_text("10001")
        expect(q("#secret")).to_have_value("")
        q("#change").click()
        q("#filter").fill("三里墩")
        expect(q("#name")).to_contain_text("三里墩")
        q("#query").click()
        expect(q("#match")).to_have_text("匹配一致")
        q("#return").click()
        expect(q("#library")).to_be_visible()
        srv.app = CoordinateWindow(home)
        page.goto(url, wait_until="networkidle")
        expect(q("#keyStatus")).to_have_text("已加密保存")
        q("#batch").click()
        q("#no").click()
        assert mock.call_count == 3
        q("#batch").click()
        q("#yes").click()
        expect(q("#message")).to_contain_text("已查 2 站")
        assert mock.call_count == 5
        page.set_viewport_size({"width":385,"height":820})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        q("#forget").click()
        q("#yes").click()
        expect(q("#entry")).to_be_visible()
        expect(q("#secret")).to_have_value("")
        assert not (home / "amap-key.dpapi").exists()
        q("#return").click()
        expect(q("body")).to_contain_text("已退出坐标工具")
        assert not errors, errors
        print("PASS: setup, query, bad replacement, filter, restart, batch, narrow screen, clear")


if __name__ == "__main__":
    main()
