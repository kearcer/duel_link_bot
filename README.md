# Duel Link Bot

这是一个面向 Windows + MuMu 12/ADB 的《Yu-Gi-Oh! Duel Links》自动阶段脚本包。仓库根目录放阶段执行入口，`tools` 目录放 ROI 获取/标注工具和识别辅助代码。

## 快速使用

### 图形界面（Duel Stages Assistant v2.0）

双击或运行以下命令即可打开桌面图形助手：

```powershell
.\run_duel_gui.bat
```

或通过 Python 直接启动：

```powershell
python .\duel_stages_gui.py
# 或
python .\duel_stages.py --gui
```

GUI 支持：
- **标准模式**（Stage 1/2/3/4/6 一一列举）与 **活动模式**（Stage 5/7 可折叠展开）
- **自定义组合循环**：自由添加/删除/排序任意阶段组合（含标准+活动混合编排）、自定义循环轮次（`0` 为无限）、轮间休眠分钟数、结束后自动关机
- **运行监控**：实时运行状态机、耗时、循环进度、模拟器画面实时捕获及 ROI 匹配框与点击坐标叠加
- **实时日志**：多视图过滤（全部/动作与点击/警告与错误/精简模式）、清空、导出、打开日志文件与自动滚动
- **全局控制与设置**：随时暂停/继续/停止、自动网络异常恢复开关与上限配置、自动决斗负样本检测开关、一键连接 MuMu 与配置自动持久化

### 命令行使用

推荐从 GitHub Releases 下载最新的 `duel-stage-bot-*.zip`，解压后进入目录运行：

```powershell
.\run_duel_stage.bat
```

也可以通过命令行直接执行自定义组合循环：

```powershell
python .\duel_stages.py --loop 1,2,4 --rounds 2 --rest 5
python .\duel_stages.py --loop 1,5,7 --rounds 0 --rest 3
```

手动双击或不带参数运行时，会提示选择 Stage 0–7；开机自动流程仍显式传入 `0`，直接执行 Stage 0，不等待选择。也可以直接指定阶段：

```powershell
.\run_duel_stage.bat 1
.\run_duel_stage.bat 2
.\run_duel_stage.bat 3
.\run_duel_stage.bat 5
.\run_duel_stage.bat 6
.\run_duel_stage.bat 7
```

阶段含义由脚本内逻辑定义：

- `0`：组合阶段入口。
- `1`：路人决斗流程。
- `2`：传奇决斗者世界巡检流程。
- `3`：传送门循环决斗流程。
- `4`：竞技场校色对战循环流程。
- `5`：主页事件救援决斗循环流程。
- `6`：传送门手动决斗循环流程。
- `7`：主页事件决斗之路循环流程。

## Windows 登录后自动启动

自动流程会启动 MuMu，优先检测模拟器内是否安装 UU 加速器（`com.netease.uu`）：若已安装则打开 UU 加速器并在 UU 中加速且启动 Duel Links；若未安装 UU，则回退打开模拟器里的 Mclash（Clash Meta for Android）并开启代理服务后再启动 Duel Links，最后运行 Stage 0。先复制配置模板：

```powershell
Copy-Item .\auto_workflow_config.bat.example .\auto_workflow_config.bat
notepad .\auto_workflow_config.bat
```

按实际环境修改 `MUMU_MANAGER`、`MUMU_INDEX`、`WORK_DIR` 和 ADB 参数。总控脚本使用 MuMuManager 启动指定安卓实例，而不是只打开模拟器管理器。UU 加速器包名默认为 `com.netease.uu`，Mclash Android 包名默认为 `com.github.metacubex.clash.meta`。若游戏停在标题界面需要点击一次，将 `TAP_TITLE_SCREEN` 设为 `1`，并确认点击坐标正确。默认不执行标题点击。

游戏包名 `GAME_PACKAGE` 默认为 `jp.konami.duellinks`：
- **优先 UU 加速器**：通过 `pm path` 检测到 `UU_PACKAGE` 已安装时，先启动 UU，再由 `tools\ensure_uu_acceleration.ps1` 自动处理弹窗/VPN 授权并在 UU 内点击加速或“打开游戏”启动 Duel Links，同时通过 `dumpsys activity services` 与 `dumpsys connectivity` 确认 `UUVpnService` 与 VPN `tun` 处于运行状态且游戏已进入前台。若 UU 未登录或加速/启动未确认，会报错停止并保存诊断截图到 `%LOCALAPPDATA%\DuelLinkBot\logs`。
- **Mclash 回退**：当未安装或未配置 `UU_PACKAGE` 时，回退执行原有 Mclash 流程。`tools\ensure_mclash_proxy.ps1` 最多进行 3 轮启动与确认：优先通过 Mclash 自带的 `START_CLASH` 外部控制 Intent 启动代理服务，必要时回退到识别主界面“已停止/点此启动”卡片并点击，同时支持自动确认 Android VPN 授权弹窗；只有通过 `dumpsys activity services` 确认 `TunService`（且 VPN/tun 已连接）或 `ClashService` 处于前台运行状态后才放行，随后通过 ADB 启动游戏。
- 确认加速/代理与游戏启动后，最多等待约 20–40 秒确认游戏进入前台，再等待 `GAME_WAIT_SECONDS`（默认 40 秒）加载。执行 Stage 0 前会再次检查前台应用；检查失败会报错并停止。

先手动运行 `auto_workflow.bat` 验证完整启动流程。注册“当前用户登录时、延迟 15 秒、最高权限运行”的计划任务，需要在管理员 PowerShell 中执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\register_auto_workflow_task.ps1
```

该任务以当前登录用户的交互会话运行，以便模拟器和游戏显示在桌面上。自动流程会优先通过 ADB 启动 UU 加速器并在 UU 中加速且打开 Duel Links（若未安装 UU 则回退启动 Mclash 并开启代理服务后再启动 Duel Links），然后在同一个终端中调用 `run_duel_stage.bat 0` 单次运行 Stage 0，并沿用同一个 ADB 路径和设备；不会另外弹出一个终端窗口。日志出现 `[4/4]` 和 `Starting Stage 0...` 表示已进入阶段执行；若未出现，请检查前面的错误或等待提示。不依赖向交互菜单管道输入按键，阶段结束后进程退出，不会停在菜单或 `pause`。

Windows 启动快捷方式使用 `tools\start_auto_workflow.ps1`，默认延迟 15 秒，再调用同一个总控脚本。启动日志保存在 `%LOCALAPPDATA%\DuelLinkBot\logs\startup-*.log`，包含标准输出、错误和退出码；运行期间终端显示日志路径，详细进度请查看日志。失败时窗口保留，按 Enter 后关闭。若工作目录暂不可用，入口最多等待 120 秒；不会在失败后自动重复执行游戏操作。快捷方式和计划任务只需启用一种，避免重复运行。

## ADB 配置

脚本通过 ADB 截图和点击模拟器。默认按以下顺序查找 ADB：

1. 程序目录下的 `adb.exe`
2. 程序目录下的 `platform-tools\adb.exe`
3. 系统 `PATH` 中的 `adb`

如果 ADB 在其他位置，可以设置环境变量：

```powershell
$env:DUEL_STAGE_ADB="D:\path\to\adb.exe"
.\run_duel_stage.bat 1
```

也可以直接运行 Python 入口并传参：

```powershell
python .\duel_stages.py 1 --adb "D:\path\to\adb.exe" --device "127.0.0.1:16384"
```

未指定 `--device` 时脚本会自动选择在线 ADB 设备；如果没有在线设备，会尝试调用 ADB 同目录的 `MuMuManager.exe` 连接 MuMu 实例，并尝试连接 MuMu 常见的 `127.0.0.1:16384`、`127.0.0.1:7555`。如果你的 MuMu 使用其他端口，可以用逗号分隔配置：

```powershell
$env:DUEL_STAGE_ADB_CONNECT="127.0.0.1:16416,127.0.0.1:7555"
.\run_duel_stage.bat 1
```

## 源码运行

如果不使用 Release 里的 exe，也可以直接运行源码：

```powershell
python -m pip install -r requirements.txt
.\run_duel_stage.bat 1
```

依赖主要是 `Pillow`、`numpy`、`opencv-python`。

## ROI 标注工具

ROI 工具用于查看、维护和新增 `ROI_DB` 中的识别模板。它随仓库上传，但不会进入 CI 的 exe 打包流程。

源码方式运行：

```powershell
python -m pip install -r requirements.txt
.\tools\run_roi_tool.bat
```

工具默认加载根目录下的 `ROI_DB`。如果没有配置 ADB，工具仍会启动，可以通过“加载截图”查看和维护已有 ROI。

ROI 工具可用这些环境变量覆盖默认值：

```powershell
$env:ADB_PATH="D:\path\to\adb.exe"
$env:DEVICE="127.0.0.1:16384"
.\tools\run_roi_tool.bat
```

未设置 `DEVICE` 时，ROI 工具截图也会自动发现在线设备，并使用 `DUEL_STAGE_ADB_CONNECT` 尝试连接 MuMu 端口。

## 目录结构

```text
run_duel_stage.bat        # 阶段执行入口，Release 包中优先调用 duel_stages.exe
run_duel_gui.bat          # 图形界面入口，Release 包中优先调用 duel_stages.exe --gui
auto_workflow.bat         # 启动模拟器、游戏和 Stage 0 的总控入口
auto_workflow_config.bat.example # 自动启动配置模板
duel_stages.py            # 阶段自动化主逻辑
duel_stages_gui.py        # 桌面图形助手主界面
requirements.txt          # 源码运行依赖
duel_stages.spec          # PyInstaller 打包配置
build.ps1                 # 本地打包脚本
ROI_DB/                   # 已有 ROI 模板和配置
tools/
  register_auto_workflow_task.ps1 # 注册登录时运行的计划任务
  run_roi_tool.bat        # ROI 标注工具入口，不参与 CI exe 打包
  roi_tool.py             # ROI GUI 标注工具
  roi_manager.py          # ROI 配置读写和坐标缩放
  template_matcher.py     # OpenCV 模板匹配
  light_cyan_duelist_detector.py
```

## 本地打包

在仓库根目录执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

构建产物会生成在 `package`，其中包含：

- `duel_stages.exe`
- `run_duel_stage.bat`
- `run_duel_gui.bat`
- `auto_workflow.bat`
- `auto_workflow_config.bat.example`
- `requirements.txt`
- `tools/`
- `ROI_DB/`
- `README.md`

## GitHub Actions 打包

[.github/workflows/build-duel-stage.yml](.github/workflows/build-duel-stage.yml) 会在 Windows runner 上构建 `duel_stages.exe`。

- push 到 `master`、pull request、手动触发 workflow：上传 Actions artifact。
- 推送 `v*` tag：上传 artifact，并创建 GitHub Release。

当前 workflow 会强制 Python 使用 UTF-8 输出，避免 Windows runner 在打印中文帮助文本时使用 `cp1252` 导致编码失败。

## 注意事项

- 请先启动 MuMu 12，并开启 ADB/调试功能。
- 建议只保持一个模拟器实例在线；多个设备在线时脚本默认选择第一个，可用 `--device` 指定。
- `ROI_DB` 中的模板和坐标与截图分辨率相关，实际使用前建议先用 ROI 工具验证关键模板。
- 脚本会执行 ADB 点击操作，运行前请确认游戏停留在预期页面。
