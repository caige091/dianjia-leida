# 电价雷达：技术说明

在 Windows 上可按下方“源码运行与构建”运行或打包程序。构建产物保存在本地 `dist/`，不纳入仓库。

## 本地结构

- desktop.py 只监听 127.0.0.1，默认端口 18763。界面位于 ui/，无需 Node 或 CDN。Windows 启动时优先调用 Edge 应用窗口，依次回退至 Chrome、默认浏览器。
- 本机服务常驻，关闭窗口、刷新或界面长时间无响应不影响采集。双击程序重新查看进度。右上角“退出程序”会等待当前站处理完成、保存进度后退出。界面断线仅重试读取状态，不自动重发手机操作。
- collector.py 调用 amap_phone_test.py 操作安卓手机。只处理当前高德充电站列表，不会自动改定位、调整高德筛选条件或处理弹窗。遇到未知页面请恢复原列表再继续。
- 手机暂时没有返回完整的控件树时，等待 0.7 秒和 1.5 秒，最多重读两次。只重读当前页面，每次检查前台应用和锁屏状态，不重放点击或滑动。连续失败保留断点，日志记录失败类型，不保存控件树。
- 支持从柱状图或带右侧“查看”按钮的当前单价进入分时表。单价行左侧文字不限。无运营商署名时复核充电类型和完整分时表。首行 00:01 起价时保留原始起点，00:00 不推算价格。
- 无趋势图、单价右侧为“扫码”时，仅在金额和扫码属于两个独立、并排且不重叠的可点击区域时点击金额。忽略评价和推荐区的价格。
- 首屏没有价格入口时先重读页面。如果入口仍未出现或被底部工具栏遮挡，最多上滑三次，每次重新核对站名并定位价格。无法确认本站时停止操作。
- 详情页站名末尾有省略号时，核对已显示的站名开头、桩型和总桩数。若当前列表中有多个可读站点同时符合，停止采集。保存和去重始终使用列表完整站名。
- 有站名和唯一单价的无标签卡片也会进入详情核对。类型以明确的快充、超充标签为准，未提供则保存为“未标注”。明确慢充的站点跳过。缺失的桩数及空闲数以 null 存储，界面显示未知，CSV 留空。
- 同一站在不同页面分别标为快充和超充时，按快充保存。单个页面同时列出两种类型时仍跳过。
- 价目表最后一段的结束时间为 00:00 时按 24:00 保存，单段 00:00–00:00 表示全天。
- storage.py 在 SQLite 中按来源、站名、地址和充电类型保存历史快照。每站入库与写入任务进度在同一事务中完成。首次启动只导入 samples/amap-phone-2026-12-15.json。
- 默认在点击前按完整站名去重，统一全半角、大小写和空白。地址、桩数、类型和卡片位置不影响采集去重。选择主动更新时每个站名在本次任务内至多采一次。续采沿用原任务的模式，跳过项不占指定数量。
- 程序只读取已能从高德控件获得的内容。价格表超过一屏或含多个充电类型的页面未做适配。程序不会为不可识别的站点猜测数据。自动化采集、存储和展示应符合[高德服务条款](https://cache.amap.com/h5/h5/publish/241/index.html)及相应许可。

## 高德坐标核验

在“站点管理”点“高德坐标”，或用 `python -B -X utf8 desktop.py --coordinates` 打开独立坐标窗口。独立窗口仅读取站点表，原采集任务不受影响；默认端口 18764，闲置 30 分钟后退出。主程序端口仍为 18763。

- 选择城市和站点，输入[高德 Web 服务 Key](https://lbs.amap.com/api/webservice/create-project-and-key)，点“验证并试查 1 站”。验证会实际发出[地点搜索请求](https://lbs.amap.com/api/webservice/guide/api-advanced/newpoisearch)。接口成功但没有候选时，也会保存有效的 Key。更换失败会保留旧配置。
- 仅在用户主动试查时向高德发送 Key、城市，以及完整站名或备用搜索词。备用词来自简化站名和站点地址中的道路名。每站先查完整站名；没有精确匹配项时，最多再查两个备用关键词，然后用输入提示取得 POI ID 并查详情。单站最多五次请求，候选按 POI ID 合并；输入提示结果只有同名且地址校验一致时才自动匹配，其他结果显示为待核对。连续试查仅包含当前筛选下未查过的前 10 站，需先确认清单，遇错停止。右上角统计站点核验次数与完成数，实际请求数和计费以高德控制台为准。
- Windows DPAPI 以当前用户身份保护密钥。密文在数据目录单独的 `amap-key.dpapi` 中，默认路径为 `%LOCALAPPDATA%\ChargeTime`。导出、备份和日志不包含 Key。“清除”仅移除本机配置，不会在高德平台注销密钥。
- 只有城市、区县、详细地址和站名一致且唯一时才标为匹配。坐标为 GCJ-02，区分地点与车辆入口。结果仅在当前页展示，刷新或离开页面后清空。点击坐标可在高德地图查看该点。长期保存和对外展示前请确认[服务协议](https://lbs.amap.com/pages/terms)及对应授权。

## 源码运行与构建

在项目根目录使用 Windows PowerShell，已用 Python 3.10、PyInstaller 6.22.2 验证。源代码运行和本地存储只依赖标准库，手机采集还依赖 Android SDK 的 adb.exe。旧截图验证脚本的 OCR 依赖不需要装入桌面程序。

~~~powershell
python -B -X utf8 desktop.py
python -m pip install pyinstaller==6.22.2
python -m PyInstaller --workpath .qa\build --distpath dist EnergyRadar.spec
~~~

开发时可运行以下命令在不同端口和空白数据库中调试，生产库默认为 %LOCALAPPDATA%\ChargeTime\stations.sqlite3。请勿用多个服务并发操作同一任务库。

~~~powershell
python -B -X utf8 desktop.py --data-dir .qa\dev --port 18766 --empty
~~~

## 离线回归

以下测试使用临时数据库、模拟控件和模拟手机，不会控制实际设备。浏览器测试需 Chrome，也可通过 TEST_CHROME 指定 Chrome 可执行文件。成品测试使用刚构建的 EXE。

~~~powershell
python -B -X utf8 -m unittest discover -s samples
python -B -X utf8 -m unittest discover -s tests
python -B -X utf8 tests/check_package.py
python -m pip install playwright
python -B -X utf8 tests/browser_flow.py
python -B -X utf8 tests/browser_coordinates.py
~~~
