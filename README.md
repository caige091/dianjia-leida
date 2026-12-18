# 电价雷达

查看充电站的分时电价，比较预计到站时的价格。项目包含 Windows 本地比价与采集界面，以及使用本地数据的 Android 比价应用。

> 仓库中的样本数据采集于 2026 年 12 月；实际价格请以充电站现场为准，参考价不含停车费。

## 使用流程

```mermaid
flowchart LR
    A[手机打开高德充电站列表] --> B[桌面端采集]
    B --> C[本地保存站点与分时价格]
    C --> D[选择到站时间并比价]
    C --> E[导出数据并构建 Android 应用]
    C --> F[按需核验高德坐标]
```

### 第一步：打开高德充电站列表

在 Android 手机上打开高德地图，搜索“充电站”，进入带有站点名称和价格的列表页面，如下图所示。保持手机解锁并停留在此列表，再连接电脑进行采集。

<img src="docs/images/amap-station-list.png" alt="高德地图充电站列表页面示意" width="360">

<sub>示意图基于实际页面，经 AI 隐私处理和重绘；顶部地图与距离数值已遮挡，站点信息和价格仅供示意。</sub>

### 到站比价

选择预计到站时间，在 24 小时价格曲线上比较站点，并按站名、类型或到站价筛选。

### 手机采集与坐标核验

桌面端通过 USB 连接 Android 手机，读取高德当前充电站列表中的可识别信息，保存到本地；也可以主动查询和核对站点坐标。

### Android 比价

Android 应用使用打包在应用内的站点数据，可选择到站时刻查询参考价格，按价格或距离排序、设置距离范围，并查看分时价和打开地图。

[下载 Android 最新测试版](https://github.com/caige091/dianjia-leida/raw/refs/heads/main/downloads/dianjia-leida.apk)。该版本使用调试签名，站点价格为离线快照。

## 快速开始

在 Windows 的项目根目录运行（需要 Python 3.10）：

```powershell
python -B -X utf8 desktop.py
```

浏览器界面由本机服务提供，默认地址为 `http://127.0.0.1:18763/`。首次启动会导入仓库中的样本数据；数据默认保存在 `%LOCALAPPDATA%\ChargeTime`。

如需手机采集，还需要 Android SDK 的 `adb.exe`、开启 USB 调试并授权的 Android 手机。保持手机解锁，打开高德充电站列表，再在桌面端选择“手机采集”。程序只处理当前列表，不会自动修改定位或筛选条件。

## 坐标核验

在“站点管理”中选择“高德坐标”，或单独运行：

```powershell
python -B -X utf8 desktop.py --coordinates
```

输入[高德 Web 服务 Key](https://lbs.amap.com/api/webservice/create-project-and-key)后，主动试查会向高德发送城市和站点查询信息，可能产生接口调用费用。Key 使用 Windows DPAPI 按当前用户加密保存在本机；查询结果需核对，坐标系为 GCJ-02。详细行为见[技术说明](docs/technical-notes.md#高德坐标核验)。

## 构建

Windows 桌面版可使用 PyInstaller 打包：

```powershell
python -m pip install pyinstaller==6.22.2
python -m PyInstaller --workpath .qa\build --distpath dist EnergyRadar.spec
```

Android 版需要 JDK、Android SDK Platform 36 和 Build Tools 35.0.0。设置 `ANDROID_SDK_ROOT` 后运行：

```powershell
.\android-app\build.ps1
```

生成的调试 APK 位于 `android-app/build/电价雷达.apk`。构建产物和调试签名文件不纳入仓库。

## 数据与限制

- 桌面端使用 SQLite 保存历史快照；Android 端使用打包时的本地数据，不会自动同步桌面数据库。
- 采集目前只适配可识别的单一充电类型、且分时价格表在一屏内的站点；无法确认时停止或跳过，不推测数据。
- 站点信息、价格与坐标可能发生变化。采集、存储和展示数据前，请确认[高德服务条款](https://cache.amap.com/h5/h5/publish/241/index.html)、[地图服务协议](https://lbs.amap.com/pages/terms)及相应授权。

更详细的采集规则、密钥处理、运行参数和测试命令见[技术说明](docs/technical-notes.md)。
