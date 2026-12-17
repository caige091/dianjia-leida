"""界面测试。仅使用临时数据库和模拟手机。需另装 Python Playwright 和 Chrome。"""
import contextlib
import json
from pathlib import Path
import os
import sys
import tempfile
import threading
from unittest.mock import patch

from playwright.sync_api import sync_playwright, expect

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from desktop import App, Handler, LocalServer, LOOPBACK
from test_collector import FakePhone, _page, FIRST, SECOND


def verify(browser, url, temp, release, visiting, app):
    page=browser.new_page(viewport={'width':1300,'height':865},locale='zh-CN')
    page.set_default_timeout(5400)
    errors=[]
    page.on('pageerror',lambda e: errors.append(str(e)))
    page.goto(url,wait_until='networkidle')
    def screen(name):
        if os.environ.get("UI_SHOTS"):
            page.screenshot(path=str(ROOT/'.qa'/(name+'.png')),full_page=True)
    q=page.locator
    expect(q('#prices tbody tr')).to_have_count(2)
    def choose(value):
        q('#arrival').fill(value)
        q('#arrival').dispatch_event('change')
    def check_prices(value, expected):
        choose(value)
        expect(q('.focus-price')).to_have_text(expected)
    check_prices('09:59',['0.57','0.65'])
    check_prices('10:00',['0.57','0.57'])
    check_prices('14:00',['0.76','0.79'])
    check_prices('20:00',['0.86','1.06'])
    check_prices('23:59',['0.76','0.79'])
    check_prices('00:00',['0.76','0.79'])
    q('#chart').press('ArrowRight')
    expect(q('#arrival')).to_have_value('00:05')
    q('#chart').click(position={'x':560,'y':120})
    assert q('#arrival').input_value()!='00:05'
    check_prices('20:30',['0.86','1.06'])
    screen('price')
    q('#cap').fill('0.95')
    expect(q('#prices tbody tr')).to_have_count(1)
    q('#cap').fill('')
    q('#keyword').fill('三里墩')
    expect(q('#prices .focus-price')).to_have_text('1.06')
    q('#prices .star').click()
    expect(q('#prices .star')).to_have_attribute('aria-pressed','true')
    q('#keyword').fill('')
    q('#favOnly').click()
    expect(q('#prices tbody tr')).to_have_count(1)
    q('#prices .station-title').first.click()
    expect(q('#detail tbody tr')).to_have_count(8)
    expect(q('#detail tr.selected')).to_contain_text('1.06')
    screen('drawer')
    q('#detail [data-close]').click()
    q('#favOnly').click()
    q('[data-page=library]').click()
    screen('db')
    for mode,suffix in [('backup','json'),('export','csv')]:
        with page.expect_download() as info:
            q('[data-action='+mode+']').click()
        dest=Path(temp)/('output.'+suffix)
        info.value.save_as(dest)
        assert '三里墩' in dest.read_text(encoding='utf-8-sig')
    q('#dbSearch').fill('三里墩')
    q('#dbTable .danger').first.click()
    q('#confirm').click()
    expect(q('#dbCount')).to_have_text('1')
    q('#upload').set_input_files(str(Path(temp)/'output.json'))
    q('#confirm').click()
    expect(q('#dbCount')).to_have_text('2')
    expect(q('#dbTable .star.on')).to_have_count(1)
    file=Path(temp)/'output.json'
    saved=json.loads(file.read_text(encoding='utf-8'))
    for s in saved['stations']:
        s.update(observedAt='2026-12-16T09:28:00+08:00',idleAtDetail=1)
    file.write_text(json.dumps(saved,ensure_ascii=False),encoding='utf8')
    q('#upload').set_input_files(str(file))
    q('#confirm').click()
    expect(q('#dbInfo')).to_contain_text('4 次采集')
    q('#dbTable .link').first.click()
    expect(q('#version option')).to_have_count(1)
    expect(q('#detail')).to_contain_text('2 次采集，1 个价格版本')
    q('#allHistory').click()
    expect(q('#version option')).to_have_count(2)
    q('#version').select_option('1')
    q('#allHistory').click()
    expect(q('#version option')).to_have_count(1)
    q('#detail [data-close]').click()
    q('[data-page=collect]').click()
    screen('job')
    expect(q('#duplicatePolicy')).to_have_value('skip')
    q('#limit').fill('2')
    q('[data-action=start]').click()
    q('#confirm').click()
    expect(q('#runState')).to_have_text('采集中')
    assert visiting.wait(3)
    page.route('**/api/ping',lambda route:route.abort())
    expect(q('#offline')).to_contain_text('自动重连',timeout=7500)
    page.unroute('**/api/ping')
    expect(q('#offline')).to_be_hidden()
    expect(q('#runState')).to_have_text('采集中')
    q('[data-action=quit]').click()
    expect(q('#modal')).to_contain_text('后台继续')
    q('#modal [data-close]').last.click()
    page.close()
    page=browser.new_page(viewport={'width':1300,'height':865},locale='zh-CN')
    page.on('pageerror',lambda e: errors.append(str(e)))
    page.goto(url,wait_until='networkidle')
    q=page.locator
    q('[data-page=collect]').click()
    expect(q('#runState')).to_have_text('采集中')
    q('[data-action=pause]').click()
    expect(q('#runState')).to_have_text('正在暂停')
    release.set()
    expect(q('#runState')).to_have_text('已暂停',timeout=8000)
    screen('paused')
    page.reload(wait_until="networkidle")
    q('[data-page=collect]').click()
    expect(q('#runState')).to_have_text('已暂停')
    q('[data-action=resume]').click()
    q('#confirm').click()
    expect(q('#runState')).to_have_text('已完成',timeout=9500)
    expect(q('#counters')).to_contain_text('已保存2')
    expect(q('#duplicatePolicy')).to_have_value('skip')
    q('[data-action=start]').click()
    expect(q('#modal')).to_contain_text('只采新站')
    q('#confirm').click()
    expect(q('#counters')).to_contain_text('已跳过2',timeout=9500)
    expect(q('#counters')).to_contain_text('已保存0')
    expect(q('#runState')).to_have_text('已完成',timeout=9500)
    screen('dedup')
    q('#duplicatePolicy').select_option('refresh')
    q('[data-action=start]').click()
    expect(q('#modal')).to_contain_text('将更新已有站点')
    q('#modal [data-close]').last.click()
    q('[data-page=library]').click()
    expect(q('#dbCount')).to_have_text("4")
    # 首时段为 00:01 时，零点不计价且不会被单价上限误筛为零元。
    partial = saved['stations'][0]
    partial['name'] = '零点缺价测试站'
    partial['periods'][0]['start'] = '00:01'
    file.write_text(json.dumps({'stations':[partial]},ensure_ascii=False),encoding='utf8')
    q('#upload').set_input_files(str(file))
    q('#confirm').click()
    expect(q('#dbCount')).to_have_text("5")
    q('[data-page=compare]').click()
    q('#keyword').fill('零点缺价测试站')
    check_prices('00:00',['暂无报价'])
    q('#prices .station-title').first.click()
    expect(q('#detail .head-price')).to_contain_text('暂无报价')
    q('#detail [data-close]').click()
    q('#cap').fill('1')
    expect(q('#prices tbody tr')).to_have_count(0)
    q('#cap').fill('')
    check_prices('00:01',[f"{partial['periods'][0]['reference']:.2f}"])
    partial.update(name='未标注类型测试充电站',type='未标注',idleAtDetail=None,idleAtList=None,totalDisplayed=None)
    file.write_text(json.dumps({'stations':[partial]},ensure_ascii=False),encoding='utf8')
    q('[data-page=library]').click()
    q('#upload').set_input_files(str(file))
    q('#confirm').click()
    expect(q('#dbCount')).to_have_text('6')
    q('[data-page=compare]').click()
    q('#keyword').fill('')
    q('#kind').select_option('未标注')
    expect(q('#prices tbody tr')).to_have_count(1)
    expect(q('#prices')).to_contain_text('桩数未知')
    q('#prices .station-title').first.click()
    expect(q('#detail')).to_contain_text('未知 / 未知')
    q('#detail [data-close]').click()
    # 旧窗口面对新服务时自动刷新会话，不重复启动任务。
    app.token='replacement-test-key'
    expect(q('meta[name=local-key]')).to_have_attribute('content',app.token,timeout=12000)
    q('[data-page=collect]').click()
    expect(q('#runState')).to_have_text('已完成')
    release.clear()
    visiting.clear()
    q('#duplicatePolicy').select_option('refresh')
    q('[data-action=start]').click()
    q('#confirm').click()
    expect(q('#runState')).to_have_text('采集中')
    assert visiting.wait(3)
    q('[data-action=quit]').click()
    q('#confirm').click()
    assert app.finishing.wait(3)
    assert not app.quit_replied.is_set()
    assert app.jobs.status()['state']=='pausing'
    release.set()
    expect(q('#exitStatus')).to_contain_text('已退出')
    expect(q('#offline')).to_be_hidden()
    assert not errors,errors
    page.close()


def main():
    with tempfile.TemporaryDirectory() as tmp,contextlib.ExitStack() as stack:
        srv=stack.enter_context(LocalServer((LOOPBACK,0),Handler))
        srv.host='%s:%s'%srv.server_address
        srv.app=app=App(Path(tmp))
        stack.callback(app.jobs.shutdown)
        fake=FakePhone([_page([FIRST,SECOND],end=True)])
        app.jobs.phone_factory=lambda:fake
        release=threading.Event()
        visiting=threading.Event()
        def visit(*a):
            visiting.set()
            release.wait(35)
            station, nodes = fake.visit(*a)
            # 更新同一站时模拟新的采集时刻，避免触发同一快照去重。
            station['observedAt']=f'2026-12-16T10:00:{len(fake.taps):02d}+08:00'
            return station, nodes
        stack.enter_context(patch("desktop.detect",return_value=dict(serial='example',model='测试设备')))
        stack.enter_context(patch("collector.round_trip",side_effect=visit))
        for target in ("amap_phone_test.adb","collector.adb"):
            stack.enter_context(patch(target,side_effect=AssertionError("不能连接真实手机")))
        threading.Thread(target=srv.serve_forever,daemon=True).start()
        stack.callback(srv.shutdown)
        stack.callback(release.set)
        with sync_playwright() as p:
            browser=p.chromium.launch(executable_path=os.getenv("TEST_CHROME",r"C:\Program Files\Google\Chrome\Application\chrome.exe"),headless=True)
            try:
                verify(browser,'http://'+srv.host+'/',tmp,release,visiting,app)
                assert app.quit_replied.wait(2)
                assert fake.taps == [FIRST,SECOND,FIRST], fake.taps
                assert app.jobs.status()['state']=='paused'
                assert app.jobs.status()['done']==1, app.jobs.status()
                print('PASS: prices, library, auto reconnect, reopen while running, resume, renewed session, graceful quit')
            finally:
                browser.close()


if __name__=='__main__':
    main()
