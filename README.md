# Duel Link Bot

这是一个面向 Windows + MuMu 12/ADB 的《Yu-Gi-Oh! Duel Links》自动阶段脚本包。仓库根目录放阶段执行入口，`tools` 目录放 ROI 获取/标注工具和识别辅助代码。

## 快速使用

推荐从 GitHub Releases 下载最新的 `duel-stage-bot-*.zip`，解压后进入目录运行：

```powershell
.\run_duel_stage.bat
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

自动流程会启动 MuMu，通过 ADB 打开模拟器里的迅游，识别游戏入口并确认迅游明确显示该游戏“加速成功”，之后才允许启动 Duel Links、运行 Stage 0。先复制配置模板：

```powershell
Copy-Item .\auto_workflow_config.bat.example .\auto_workflow_config.bat
notepad .\auto_workflow_config.bat
```

按实际环境修改 `MUMU_MANAGER`、`MUMU_INDEX`、`WORK_DIR` 和 ADB 参数。总控脚本使用 MuMuManager 启动指定安卓实例，而不是只打开模拟器管理器。迅游 Android 包名默认为 `cn.wsds.gamemaster`；游戏入口按 UI 控件识别，不再使用固定加速点击坐标。若游戏停在标题界面需要点击一次，将 `TAP_TITLE_SCREEN` 设为 `1`，并确认点击坐标正确。默认不执行标题点击。

迅游动画持续刷新导致 `could not get idle state` 时，会自动使用随附的 `tools\xunyou-ui-dump.jar` 获取当前 UI 快照，仍检查同样的游戏标题、成功文字和停止控件，不以固定等待代替成功判断。辅助程序单次运行上限 20 秒，不修改 Android 动画设置，也不需要手动安装 APK、Java 或下载依赖。修改辅助程序源码后，开发者可运行 `powershell -NoProfile -ExecutionPolicy Bypass -File tools\build_xunyou_ui_dump.ps1` 重新生成 JAR；仅构建时需要 JDK，并下载固定版本的 Google D8 编译工具到 `build` 目录。

游戏包名 `GAME_PACKAGE` 默认为 `jp.konami.duellinks`。`tools\ensure_xunyou_acceleration.ps1` 最多进行 3 轮 UI 检查，关闭已识别的热游推荐关闭控件，并进入游戏王详情；只有游戏标题、“加速成功”和停止加速控件同时存在才放行。未知广告、UI 获取失败或未确认加速时会报错停止，并尝试保存截图到 `%LOCALAPPDATA%\DuelLinkBot\logs`，不会直接启动游戏或 Stage 0。旧配置中的 `XUNYOU_ENTRY_X/Y`、`XUNYOU_LAUNCH_X/Y`、`XUNYOU_DETAILS_WAIT_SECONDS` 和 `XUNYOU_ACCEL_WAIT_SECONDS` 不再使用。加速确认后通过 ADB 启动游戏，最多等待约 40 秒确认游戏进入前台，再等待 `GAME_WAIT_SECONDS`（默认 40 秒）加载。执行 Stage 0 前会再次检查前台应用；检查失败会报错并停止。已有本地配置无需修改。

先手动运行 `auto_workflow.bat` 验证完整启动流程。注册“当前用户登录时、延迟 15 秒、最高权限运行”的计划任务，需要在管理员 PowerShell 中执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\register_auto_workflow_task.ps1
```

该任务以当前登录用户的交互会话运行，以便模拟器和游戏显示在桌面上。自动流程通过 ADB 启动迅游 Android 应用并点击对应入口，然后在同一个终端中调用 `run_duel_stage.bat 0` 单次运行 Stage 0，并沿用同一个 ADB 路径和设备；不会另外弹出一个终端窗口。日志出现 `[4/4]` 和 `Starting Stage 0...` 表示已进入阶段执行；若未出现，请检查前面的错误或等待提示。不依赖向交互菜单管道输入按键，阶段结束后进程退出，不会停在菜单或 `pause`。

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
auto_workflow.bat         # 启动模拟器、游戏和 Stage 0 的总控入口
auto_workflow_config.bat.example # 自动启动配置模板
register_auto_workflow_task.ps1 # 注册登录时运行的计划任务
duel_stages.py            # 阶段自动化主逻辑
requirements.txt          # 源码运行依赖
duel_stages.spec          # PyInstaller 打包配置
build.ps1                 # 本地打包脚本
ROI_DB/                   # 已有 ROI 模板和配置
tools/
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
- `auto_workflow.bat`
- `auto_workflow_config.bat.example`
- `register_auto_workflow_task.ps1`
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
