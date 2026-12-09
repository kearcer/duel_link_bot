from __future__ import annotations

import argparse
import logging
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

try:
    from tools.roi_manager import ROIManager
    from tools.template_matcher import TemplateMatcher
except ImportError:
    from roi_manager import ROIManager
    from template_matcher import TemplateMatcher


def app_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


APP_DIR = app_dir()
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
DB = APP_DIR / "ROI_DB" if (APP_DIR / "ROI_DB").is_dir() else BUNDLE_DIR / "ROI_DB"
LOG_FILE = APP_DIR / "duel_stages.log"
ADB = os.environ.get("DUEL_STAGE_ADB") or str(APP_DIR / "adb.exe" if (APP_DIR / "adb.exe").is_file() else APP_DIR / "platform-tools" / "adb.exe" if (APP_DIR / "platform-tools" / "adb.exe").is_file() else "adb")
DEVICE = None
DEFAULT_MUMU_ADB_ENDPOINTS = ("127.0.0.1:16384", "127.0.0.1:7555")

POLL_INTERVAL = 1.0
ENTRY_IDLE_TIMEOUT = 12.0
POST_DUEL_UNKNOWN_CLICK_INTERVAL = 1.0
TOP_QUARTER_FALLBACK_MISSES = 2
DRAG_WAIT_SECONDS = 2.0
DRAG_DISTANCE_RATIO = 0.25

MAIN_ROIS = ("传送门", "竞技场", "商店", "决斗工作室")
NETWORK_ROI = "没有发现网络链接_重启"
GOOGLE_PLAY_CRASH_ROI = "谷歌商店意外停止_关闭应用"

# 进入自动决斗阶段的统一返回值
ENTRY_AUTO_STARTED = "AUTO_DUEL_STARTED"
ENTRY_NO_RESOURCE = "NO_RESOURCE"
ENTRY_NO_DUEL = "NO_DUEL"
ENTRY_AUTO_DUEL_NEGATIVE = "AUTO_DUEL_NEGATIVE"
ENTRY_MANUAL_DUEL_STARTED = "MANUAL_DUEL_STARTED"

# 决斗结束统一处理器的返回值
POST_MAIN_PAGE = "MAIN_PAGE"
POST_PORTAL_PAGE = "PORTAL_PAGE"
POST_ARENA_DUEL_PAGE = "ARENA_DUEL_PAGE"
POST_EVENT_DUEL_PAGE = "EVENT_DUEL_PAGE"
POST_DUEL_ROAD_PAGE = "DUEL_ROAD_PAGE"

manager = ROIManager(DB)
matcher = TemplateMatcher()
logger = logging.getLogger(__name__)
network_recoveries = 0
device_is_explicit = False


class RestartCurrentStage(Exception):
    pass


# ============================================================
# ADB / 截图 / ROI 基础能力
# ============================================================


def list_adb_device_rows():
    output = subprocess.check_output([ADB, "devices"], text=True, timeout=15)
    return [
        (parts[0], parts[1])
        for line in output.splitlines()[1:]
        if len(parts := line.split()) >= 2
    ]


def list_adb_devices():
    return [serial for serial, state in list_adb_device_rows() if state == "device"]


def adb_connect_targets():
    configured = os.environ.get("DUEL_STAGE_ADB_CONNECT")
    if configured is None:
        return DEFAULT_MUMU_ADB_ENDPOINTS
    return tuple(target.strip() for target in configured.split(",") if target.strip())


def find_mumu_manager():
    configured = os.environ.get("DUEL_STAGE_MUMU_MANAGER")
    if configured:
        path = Path(configured)
        if path.is_file():
            return path

    candidates = [APP_DIR / "MuMuManager.exe"]

    adb_path = shutil.which(ADB) or ADB
    try:
        candidates.append(Path(adb_path).resolve().with_name("MuMuManager.exe"))
    except OSError:
        candidates.append(Path(adb_path).with_name("MuMuManager.exe"))

    for base_name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(base_name)
        if not base:
            continue

        base_path = Path(base)
        for pattern in (
            "Netease/*/shell/MuMuManager.exe",
            "Netease/*/MuMuManager.exe",
            "MuMu*/shell/MuMuManager.exe",
            "MuMu*/MuMuManager.exe",
        ):
            candidates.extend(base_path.glob(pattern))

    return next((path for path in candidates if path.is_file()), None)


def connect_mumu_devices():
    mumu_manager = find_mumu_manager()
    if mumu_manager is None:
        logger.info("未找到 MuMuManager.exe，跳过 MuMu 自动连接")
        return

    result = subprocess.run(
        [str(mumu_manager), "adb", "-v", "all", "-c", "connect"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    logger.info("MuMu ADB：%s", (result.stdout or result.stderr or "").strip())


def connect_adb_targets():
    for target in adb_connect_targets():
        result = subprocess.run(
            [ADB, "connect", target],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        logger.info("ADB connect %s：%s", target, (result.stdout or result.stderr or "").strip())


def format_device_error(device_rows):
    states = ", ".join(f"{serial}({state})" for serial, state in device_rows) or "无"
    targets = ", ".join(adb_connect_targets()) or "未配置"
    return (
        "未找到在线 ADB 设备，请确认 MuMu 已启动 Android 且已开启 ADB 调试；"
        f"ADB={ADB}；当前设备={states}；已尝试连接={targets}"
    )


def resolve_device():
    global DEVICE

    devices = list_adb_devices()
    if not devices:
        connect_mumu_devices()
        devices = list_adb_devices()
    if not devices:
        connect_adb_targets()
        devices = list_adb_devices()

    if not devices:
        raise RuntimeError(format_device_error(list_adb_device_rows()))

    DEVICE = devices[0]
    if len(devices) > 1:
        logger.warning("发现多个 ADB 设备，自动使用第一个：%s；可用 --device 指定", DEVICE)
    else:
        logger.info("自动发现 ADB 设备：%s", DEVICE)

    return DEVICE


def ensure_explicit_device_ready():
    rows = list_adb_device_rows()
    if any(serial == DEVICE and state == "device" for serial, state in rows):
        return DEVICE

    if ":" in DEVICE:
        result = subprocess.run(
            [ADB, "connect", DEVICE],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        logger.info("ADB connect %s：%s", DEVICE, (result.stdout or result.stderr or "").strip())
        rows = list_adb_device_rows()
        if any(serial == DEVICE and state == "device" for serial, state in rows):
            return DEVICE

    raise RuntimeError(f"指定 ADB 设备未在线：{DEVICE}；{format_device_error(rows)}")


def wait_until_device_ready():
    while True:
        try:
            device = ensure_explicit_device_ready() if device_is_explicit else resolve_device()
            logger.info("ADB 设备已就绪：%s", device)
            return device
        except (OSError, subprocess.SubprocessError, RuntimeError) as error:
            logger.warning("ADB 设备未就绪，5秒后重试：%s", error)
            time.sleep(5)


def run_adb(*args, capture_output=False):
    global DEVICE

    if not DEVICE:
        resolve_device()

    command = [ADB, "-s", DEVICE, *args]

    try:
        if capture_output:
            return subprocess.check_output(command, timeout=15)
        subprocess.run(command, check=True, timeout=15)
    except subprocess.CalledProcessError:
        if device_is_explicit:
            raise

        previous_device = DEVICE
        DEVICE = None
        resolve_device()

        if DEVICE == previous_device:
            raise

        logger.warning("ADB 设备已变更：%s -> %s，正在重试", previous_device, DEVICE)
        command = [ADB, "-s", DEVICE, *args]

        if capture_output:
            return subprocess.check_output(command, timeout=15)
        subprocess.run(command, check=True, timeout=15)


def capture_screen():
    from io import BytesIO
    from PIL import Image

    return Image.open(
        BytesIO(run_adb("exec-out", "screencap", "-p", capture_output=True))
    ).convert("RGB")


def match_roi(name, screen=None):
    logger.info("[Match] 正在匹配：%s", name, stacklevel=2)

    config = manager.load(name)
    threshold = float(
        config.get("matcher", {}).get("threshold", config.get("threshold", 0.85))
    )

    if not 0 <= threshold <= 1:
        raise ValueError(f"{name}: threshold must be between 0 and 1")

    if screen is None:
        screen = capture_screen()

    matched = matcher.match(
        screen,
        manager.path(name) / "roi.png",
        config,
        threshold,
    )["matched"]

    logger.info(
        "[Match] 匹配结果：%s — %s",
        name,
        "成功" if matched else "失败",
        stacklevel=2,
    )
    return matched


def click_roi_center(name):
    logger.info("[Click] 正在点击：%s", name, stacklevel=2)

    screen = capture_screen()
    roi = manager.get_scaled_rect(name, *screen.size)
    x = round(roi["x"] + roi["width"] / 2)
    y = round(roi["y"] + roi["height"] / 2)

    if not (0 <= x < screen.width and 0 <= y < screen.height):
        raise ValueError(f"{name}: ROI center is outside the screenshot")

    run_adb("shell", "input", "tap", str(x), str(y))
    time.sleep(POLL_INTERVAL)


def roi_center(name, screen=None):
    if screen is None:
        screen = capture_screen()

    roi = manager.get_scaled_rect(name, *screen.size)
    return {
        "x": round(roi["x"] + roi["width"] / 2),
        "y": round(roi["y"] + roi["height"] / 2),
    }


def drag_between_points(start, end, duration_ms=500, wait_seconds=DRAG_WAIT_SECONDS, distance_ratio=1.0):
    drag_end = {
        "x": round(start["x"] + (end["x"] - start["x"]) * distance_ratio),
        "y": round(start["y"] + (end["y"] - start["y"]) * distance_ratio),
    }
    logger.info(
        "[Drag] (%s,%s) -> (%s,%s)，目标方向 (%s,%s)",
        start["x"],
        start["y"],
        drag_end["x"],
        drag_end["y"],
        end["x"],
        end["y"],
    )
    run_adb(
        "shell",
        "input",
        "swipe",
        str(start["x"]),
        str(start["y"]),
        str(drag_end["x"]),
        str(drag_end["y"]),
        str(duration_ms),
    )
    time.sleep(wait_seconds)


def click_if_match(name, screen=None):
    if match_roi(name, screen):
        click_roi_center(name)
        return True
    return False


def click_screen_top_fifth():
    """点击图像上五分之一处的正中间。仅在结算阶段作为通用推进点击使用。"""
    logger.info("[Click] 正在点击：屏幕顶部五分之一处", stacklevel=2)

    screen = capture_screen()
    run_adb(
        "shell",
        "input",
        "tap",
        str(screen.width // 2),
        str(screen.height // 5),
    )
    time.sleep(POLL_INTERVAL)


# ============================================================
# 页面状态 / 网络恢复
# ============================================================


def handle_main_page_activity_legend(screen=None):
    if screen is None:
        screen = capture_screen()

    if match_roi("出现信息", screen):
        logger.info("[MainPage] 出现信息 -> 出现信息_关闭")
        click_roi_center("出现信息_关闭")
        screen = capture_screen()

    if not match_roi("活动传奇决斗者出现", screen):
        return False

    logger.info("[MainPage] 活动传奇决斗者出现 -> 活动传奇决斗者出现")
    click_roi_center("活动传奇决斗者出现")
    return True


def is_main_page(screen=None, restart_on_activity=False):
    if screen is None:
        screen = capture_screen()

    matched = all(match_roi(name, screen) for name in MAIN_ROIS)
    if matched and restart_on_activity and handle_main_page_activity_legend(screen):
        raise RestartCurrentStage("检测到活动传奇决斗者出现，已点击并重新执行当前 Stage")

    return matched


def is_legend_world_page(screen=None):
    if screen is None:
        screen = capture_screen()

    return (
        match_roi("传送门", screen)
        and match_roi("决斗工作室", screen)
        and not match_roi("商店", screen)
        and not match_roi("竞技场", screen)
    )


def check_and_recover_network():
    global network_recoveries

    recovered = False

    while True:
        if match_roi(GOOGLE_PLAY_CRASH_ROI):
            logger.info("[Recovery] 检测到谷歌商店意外停止，点击关闭应用")
            click_roi_center(GOOGLE_PLAY_CRASH_ROI)
            recovered = True
            continue

        if not match_roi(NETWORK_ROI):
            return recovered

        if network_recoveries >= 10:
            raise SystemExit("[Network] 累计恢复10次后仍存在网络异常，终止执行")

        network_recoveries += 1
        logger.info("[Network] 检测到网络异常，恢复 %s/10", network_recoveries)

        click_roi_center(NETWORK_ROI)
        time.sleep(10)
        click_roi_center(NETWORK_ROI)
        time.sleep(POLL_INTERVAL)
        recovered = True


def wait_until_match(name):
    while not match_roi(name):
        check_and_recover_network()
        time.sleep(POLL_INTERVAL)


def wait_until_main_page(restart_on_activity=False):
    while True:
        screen = capture_screen()

        if match_roi("战斗结束_好友列表_取消", screen):
            logger.info("[MainPage] 战斗结束_好友列表_取消 -> 战斗结束_好友列表_取消")
            click_roi_center("战斗结束_好友列表_取消")
            continue

        if match_roi("查看无名决斗者卡组_取消", screen):
            logger.info("[MainPage] 查看无名决斗者卡组_取消 -> 查看无名决斗者卡组_取消")
            click_roi_center("查看无名决斗者卡组_取消")
            continue

        if is_main_page(screen, restart_on_activity=restart_on_activity):
            return

        check_and_recover_network()
        time.sleep(POLL_INTERVAL)


def click_exit_until_main_page():
    while True:
        screen = capture_screen()
        if is_main_page(screen, restart_on_activity=True):
            return

        if match_roi("退出", screen):
            logger.info("[Exit] 退出 -> 退出")
            click_roi_center("退出")
            continue

        check_and_recover_network()
        time.sleep(POLL_INTERVAL)


def handle_main_page_pre_actions():
    handled = False

    screen = capture_screen()
    if match_roi("战斗结束_好友列表_取消", screen):
        logger.info("[MainPage] 战斗结束_好友列表_取消 -> 战斗结束_好友列表_取消")
        click_roi_center("战斗结束_好友列表_取消")
        wait_until_main_page(restart_on_activity=True)
        handled = True

    screen = capture_screen()
    if match_roi("查看无名决斗者卡组_取消", screen):
        logger.info("[MainPage] 查看无名决斗者卡组_取消 -> 查看无名决斗者卡组_取消")
        click_roi_center("查看无名决斗者卡组_取消")
        wait_until_main_page(restart_on_activity=True)
        handled = True

    screen = capture_screen()
    if handle_main_page_activity_legend(screen):
        raise RestartCurrentStage("检测到活动传奇决斗者出现，已点击并重新执行当前 Stage")

    return handled


# ============================================================
# 统一阶段 A：点击目标以后，一直处理到“自动决斗”真正启动
# ============================================================

# 每个元素：
#   (用于识别的 ROI, 匹配成功后要点击的 ROI, 点击后返回结果)
#
# click_name 为 None：
#   只把它当成已知页面状态，不点击。
#
# return_result 为 None：
#   处理完成后继续 ENTRY 循环。
#
# 以后自动决斗前出现新的简单页面，只需要在这里增加一项。
ENTRY_ACTIONS = (
    # 自动决斗：出现即点击，并结束 Entry 阶段。
    ("自动决斗", "自动决斗", ENTRY_AUTO_STARTED),

    # 传送门次数/物品不足：点击退出并结束当前进入流程。
    ("人物对话界面_物品数量不足", "退出", ENTRY_NO_RESOURCE),

    # 决斗宝珠不足/补充提示。
    ("决斗宝珠补充标识", "决斗宝珠补充页面关闭按钮", ENTRY_NO_RESOURCE),

    # 特殊活动：选择自己的卡组。
    ("角色和卡组的选择", "活动选择自己的卡组_点击", None),

    # 剧情/人物对话。
    ("人物对话界面识别", "剧情_下一步", None),

    # Stage3 第一次进入或每场结束后返回传送门人物页时，点击决斗入口。
    ("传送门人物界面_决斗", "传送门人物界面_决斗", None),
    ("传送门人物界面_超速决斗", "传送门人物界面_超速决斗", None),

    # “决斗/超速决斗”仅在手动决斗阶段作为启动入口；自动阶段只识别、不点击。
    ("决斗", "决斗", None),
    ("超速决斗", "超速决斗", None),
)


def enter_auto_duel(
    idle_timeout=None,
    orb_refill_is_resource=True,
    extra_pre_actions=(),
    auto_duel_negative_is_exit=False,
    manual_duel_start=False,
    repeat_auto_duel_click_until_hidden=False,
):
    """
    三个 Stage 共用的“进入自动决斗”处理器。

    统一扫描 ENTRY_ACTIONS：
      - 一轮截图最多处理一个命中的状态；
      - 有点击 ROI 就点击；
      - 有 return_result 就立即返回；
      - 没有 return_result 就重新截图继续匹配；
      - 自动阶段遇到“决斗/超速决斗”只确认页面，不点击；
        手动阶段才点击对应入口并返回 ENTRY_MANUAL_DUEL_STARTED。

    idle_timeout：
      - None：持续等待，直到自动决斗启动或命中资源不足。
      - 数字：连续这么多秒完全没有命中任何 ENTRY_ACTIONS 状态时，
        返回 ENTRY_NO_DUEL。

        extra_pre_actions：
            - 仅用于特定 Stage 的额外前处理动作；
            - 每个元素为 (用于识别的 ROI, 匹配后要点击的 ROI)。
    """
    last_activity = time.monotonic()
    auto_duel_button_clicked = False

    while True:
        screen = capture_screen()
        handled = False
        handled_click_name = None

        if (
            repeat_auto_duel_click_until_hidden
            and auto_duel_button_clicked
            and not match_roi("自动决斗", screen)
        ):
            logger.info("[Entry] 自动决斗按钮已消失，继续后续流程")
            return ENTRY_AUTO_STARTED

        if auto_duel_negative_is_exit and match_roi("自动决斗_负样本", screen):
            logger.info("[Entry] 命中：自动决斗_负样本")
            return ENTRY_AUTO_DUEL_NEGATIVE

        for detect_name, click_name, return_result in ENTRY_ACTIONS:
            if manual_duel_start and detect_name == "自动决斗":
                continue

            if not match_roi(detect_name, screen):
                continue

            logger.info("[Entry] 命中：%s", detect_name)
            last_activity = time.monotonic()
            handled = True
            handled_click_name = click_name
            handled_result = return_result

            if detect_name == "决斗宝珠补充标识" and not orb_refill_is_resource:
                handled_result = None

            if detect_name in ("决斗", "超速决斗") and manual_duel_start:
                click_name = detect_name
                handled_click_name = click_name
                handled_result = ENTRY_MANUAL_DUEL_STARTED
            elif detect_name in ("决斗", "超速决斗"):
                click_name = None
                handled_click_name = None
                handled_result = None
                logger.info("[Entry] 当前为自动决斗流程，不点击手动入口：%s", detect_name)

            if click_name is not None:
                logger.info("[Entry] %s -> %s", detect_name, click_name)
                click_roi_center(click_name)

            if handled_result is not None:
                if (
                    repeat_auto_duel_click_until_hidden
                    and detect_name == "自动决斗"
                ):
                    auto_duel_button_clicked = True
                    break
                return handled_result

            # 一轮只处理一个状态；处理后重新截图再判断。
            break

        if handled:
            # click_roi_center 本身已经等待 POLL_INTERVAL；
            # 只有“只识别不点击”的状态需要在这里额外等待。
            if handled_click_name is None:
                check_and_recover_network()
                time.sleep(POLL_INTERVAL)
            continue

        for detect_name, click_name in extra_pre_actions:
            if not match_roi(detect_name, screen):
                continue

            logger.info("[EntryExtra] %s -> %s", detect_name, click_name)
            last_activity = time.monotonic()
            click_roi_center(click_name)
            handled = True
            break

        if handled:
            continue

        if check_and_recover_network():
            last_activity = time.monotonic()
            continue

        if idle_timeout is not None:
            if time.monotonic() - last_activity >= idle_timeout:
                logger.info("[Entry] 指定时间内未发现进入决斗状态")
                return ENTRY_NO_DUEL

        time.sleep(POLL_INTERVAL)


# ============================================================
# 统一阶段 B：决斗胜利后，一直处理到主页面或传送门决斗页面
# ============================================================


# 所有 Stage 的结算特殊界面统一放在这里。
# 每个元素：(用于识别的 ROI, 匹配后要点击的 ROI)
# 以后新增结算弹窗，只需要往这里增加一项，不需要分别修改 Stage1/2/3。
POST_DUEL_ACTIONS = (
    ("决斗胜利_好", "决斗胜利_好"),
    ("决斗胜利_下一步", "决斗胜利_下一步"),
    ("决斗胜利_救援活动下一步", "决斗胜利_救援活动下一步"),
    ("决斗宝珠补充标识", "决斗宝珠补充页面关闭按钮"),
    ("任务提示关闭", "任务提示关闭"),
    ("决斗结束下一步", "决斗结束下一步"),
    ("决斗胜利_活动好_3倍", "决斗胜利_活动好_3倍"),
    ("决斗胜利_活动好", "决斗胜利_活动好"),
    ("活动得分_好", "活动得分_好"),
    ("活动得分_好1", "活动得分_好1"),
    ("活动得分_好2", "活动得分_好2"),
    ("活动得分_多倍_好", "活动得分_多倍_好"),
    ("活动得分_多倍_奖励倍率3_好", "活动得分_多倍_奖励倍率3_好"),
    ("活动奖励翻倍_确认", "活动奖励翻倍_确认"),
    ("人物对话界面识别", "剧情_下一步"),
)


def detect_post_duel_terminal(screen=None, extra_terminals=(), include_default_terminals=True):
    """
    统一判断结算阶段是否已经结束。

    Stage1/Stage2：通常回到标准主页面。
    Stage3：通常回到传送门人物的“决斗”界面，可以直接开始下一场。
    """
    if screen is None:
        screen = capture_screen()

    for terminal in extra_terminals:
        detect_name, result, *click_names = terminal
        if match_roi(detect_name, screen):
            if click_names:
                logger.info("[PostDuelTerminal] %s -> %s", detect_name, click_names[0])
                click_roi_center(click_names[0])
            return result

    if not include_default_terminals:
        return None

    # 先检查传送门决斗页，避免已经回到 Stage3 入口后继续乱点。
    if match_roi("传送门人物界面_决斗", screen):
        return POST_PORTAL_PAGE

    if match_roi("传送门人物界面_超速决斗", screen):
        return POST_PORTAL_PAGE

    # 某些画面中“决斗/超速决斗”本身也可作为传送门决斗界面的状态标识。
    if match_roi("决斗", screen):
        return POST_PORTAL_PAGE

    if match_roi("超速决斗", screen):
        return POST_PORTAL_PAGE

    if is_main_page(screen, restart_on_activity=True):
        return POST_MAIN_PAGE

    return None


def post_duel_click(
    click_name,
    extra_terminals=(),
    include_default_terminals=True,
    terminal_blockers=(),
):
    """
    结算阶段专用点击：
      1. 点击匹配到的 ROI 对应按钮；
            2. 等页面变化；
            3. 若此时已经到主页面/传送门决斗页，直接返回终点。
    """
    click_roi_center(click_name)

    screen = capture_screen()
    if any(match_roi(detect_name, screen) for detect_name, _ in terminal_blockers):
        return None

    terminal = detect_post_duel_terminal(screen, extra_terminals, include_default_terminals)
    if terminal:
        return terminal

    return None


def wait_and_finish_duel(
    extra_terminals=(),
    victory_already_visible=False,
    include_default_terminals=True,
    extra_actions=(),
):
    """
    三个 Stage 共用的完整决斗结算处理器。

    1. 自动决斗已经点击以后，每 15 秒检测一次“决斗胜利_好”。
    2. 检测到以后进入统一结算循环。
    3. 每一轮只处理一个匹配界面，然后重新截图。
         4. 如果连续多轮完全没有识别到已知界面，补点一次上五分之一正中间，
       用于升级/物品/动画等无 ROI 页面。
     5. 直到回到标准主页面，或者回到传送门“决斗”界面。
    """

    logger.info("[Duel] 等待战斗结束")

    if not victory_already_visible:
        while True:
            time.sleep(15)

            screen = capture_screen()
            if match_roi("决斗胜利_好", screen):
                break

            check_and_recover_network()

    logger.info("[Duel] 胜利，进入统一结算处理")

    # 先处理第一次明确的“决斗胜利_好”。
    terminal = post_duel_click(
        "决斗胜利_好",
        extra_terminals,
        include_default_terminals,
        extra_actions,
    )
    if terminal:
        logger.info("[Duel] 结算结束：%s", terminal)
        return terminal

    unknown_click_misses = 0

    while True:
        screen = capture_screen()

        handled = False

        for detect_name, click_name in extra_actions:
            if match_roi(detect_name, screen):
                logger.info("[PostDuel] %s -> %s", detect_name, click_name)
                post_duel_click(
                    click_name,
                    extra_terminals,
                    include_default_terminals,
                    extra_actions,
                )
                unknown_click_misses = 0
                handled = True
                break

        if handled:
            continue

        # 必须先判断终点，再进行任何额外点击。
        terminal = detect_post_duel_terminal(screen, extra_terminals, include_default_terminals)
        if terminal:
            logger.info("[Duel] 结算结束：%s", terminal)
            return terminal

        # 一轮截图最多执行一个明确动作；点击后重新截图。
        for detect_name, click_name in POST_DUEL_ACTIONS:
            if match_roi(detect_name, screen):
                logger.info("[PostDuel] %s -> %s", detect_name, click_name)
                terminal = post_duel_click(
                    click_name,
                    extra_terminals,
                    include_default_terminals,
                    extra_actions,
                )
                if terminal:
                    logger.info("[Duel] 结算结束：%s", terminal)
                    return terminal

                unknown_click_misses = 0
                handled = True
                break

        if handled:
            continue

        # 未识别到任何已知结算界面：
        # 用通用点击推进升级、掉落物品、经验动画等没有专门 ROI 的页面。
        if check_and_recover_network():
            unknown_click_misses = 0
            continue

        unknown_click_misses += 1
        logger.info(
            "[PostDuel] 未命中已知结算模板：%s/%s",
            unknown_click_misses,
            TOP_QUARTER_FALLBACK_MISSES,
        )
        if unknown_click_misses >= TOP_QUARTER_FALLBACK_MISSES:
            logger.info("[PostDuel] 连续未命中已知结算模板，执行通用推进点击")
            click_screen_top_fifth()
            unknown_click_misses = 0

        time.sleep(POST_DUEL_UNKNOWN_CLICK_INTERVAL)


# ============================================================
# Stage 公共入口
# ============================================================


def start_stage(number):
    global network_recoveries

    network_recoveries = 0
    logger.info("[Stage%s] 开始", number)

    screen = capture_screen()
    if match_roi("登录界面", screen):
        logger.info("[Stage%s] 启动时检测到登录界面，点击开始游戏", number)
        click_roi_center("登录界面")
        time.sleep(10)

    if is_main_page(restart_on_activity=True):
        return True

    screen = capture_screen()
    if match_roi("退出", screen):
        logger.info("[Stage%s] 启动时检测到退出按钮，尝试点击", number)
        click_roi_center("退出")

    time.sleep(3)
    screen = capture_screen()
    x = screen.width // 2
    y = screen.height // 2
    logger.info("[Stage%s] 启动时点击屏幕中心 (%s, %s)", number, x, y)
    run_adb("shell", "input", "tap", str(x), str(y))
    time.sleep(POLL_INTERVAL)

    if is_main_page(restart_on_activity=True):
        return True

    check_and_recover_network()
    logger.warning("请回到主界面")
    return False


def run_stage_until_no_restart(number, stage_func):
    while True:
        try:
            stage_func()
            return
        except RestartCurrentStage as error:
            logger.info("[Stage%s] %s", number, error)


# ============================================================
# Stage 1：路人
# ============================================================


def run_stage_1():
    if not start_stage(1):
        return

    while True:
        wait_until_main_page(restart_on_activity=True)
        time.sleep(POLL_INTERVAL)
        if handle_main_page_pre_actions():
            continue

        if match_roi("路人负样本"):
            logger.info("[Stage1] 路人负样本匹配，完成")
            return

        logger.info("[Stage1] 路人负样本未匹配，点击并尝试进入决斗")
        click_roi_center("路人负样本")

        entry_result = enter_auto_duel(
            idle_timeout=ENTRY_IDLE_TIMEOUT,
            orb_refill_is_resource=False,
        )

        if entry_result == ENTRY_NO_RESOURCE:
            logger.info("[Stage1] 检测到资源不足，阶段一结束")
            return

        if entry_result == ENTRY_NO_DUEL:
            logger.info("[Stage1] 本次点击未进入决斗，重新检查主页面/路人")
            continue

        finish_result = wait_and_finish_duel()

        if finish_result == POST_MAIN_PAGE:
            logger.info("[Stage1] 已回到主页面，继续检查路人")
            continue

        # Stage1 正常不应回到传送门决斗页，但统一处理器允许返回该状态。
        logger.warning("[Stage1] 结算后进入传送门决斗页，结束阶段一避免误操作")
        return


# ============================================================
# Stage 2：传奇决斗者世界 1~9，当前保留 9 轮逻辑
# ============================================================


def finish_stage_2():
    screen = capture_screen()

    if is_main_page(screen, restart_on_activity=True):
        logger.info("[Stage2] 已确认回到主界面")
        return

    if (
        match_roi("传送门", screen)
        and match_roi("决斗工作室", screen)
        and not match_roi("商店", screen)
        and not match_roi("竞技场", screen)
        and match_roi("切换世界", screen)
    ):
        logger.info("[Stage2] 检测到仍在世界流程中，点击切换世界返回主界面")
        click_roi_center("切换世界")
        wait_until_main_page(restart_on_activity=True)


def run_stage_2():
    if not start_stage(2):
        return

    handle_main_page_pre_actions()
    click_roi_center("切换世界")

    # 按当前需求保留：Round 1~9，每轮 World 1~9，共 81 次世界检查。
    for round_number in range(1, 10):
        for world in range(1, 10):
            time.sleep(POLL_INTERVAL)
            logger.info("[Stage2] Round %s / World %s", round_number, world)

            target = f"传奇决斗者世界{world}负样本"

            # 保留当前实际运行逻辑：直接点击该世界目标 ROI。
            click_roi_center(target)

            # 原代码这里等待约10秒判断是否进入人物对话/自动决斗。
            # 现在由统一 enter_auto_duel 完成；若持续没有任何已知进入状态，则返回 NO_DUEL。
            entry_result = enter_auto_duel(idle_timeout=10.0)

            if entry_result == ENTRY_AUTO_STARTED:
                logger.info("[Stage2] 已进入自动决斗")
                finish_result = wait_and_finish_duel()

                if finish_result == POST_PORTAL_PAGE:
                    logger.warning("[Stage2] 结算后进入传送门决斗页，结束阶段二避免误操作")
                    return

            elif entry_result == ENTRY_NO_RESOURCE:
                logger.info("[Stage2] 检测到资源不足/决斗宝珠不足，尝试返回主界面")
                finish_stage_2()
                return

            else:
                # 保留原来的 Stage2 业务分支：点击后没有进入决斗时，
                # 先执行 finish_stage_2，再判断是否已经回到主页面。
                finish_stage_2()

                if is_main_page(restart_on_activity=True):
                    logger.info("[Stage2] 检测到已回到主界面，阶段二完成")
                    return

                logger.info("[Stage2] 未进入决斗，进入下一世界")
                continue

            # 9轮 × 9世界：只有 Round9 / World9 是最后一次。
            is_last_world = round_number == 9 and world == 9

            if not is_last_world:
                while not match_roi("切换世界"):
                    check_and_recover_network()
                    time.sleep(POLL_INTERVAL)

                click_roi_center("切换世界")
            else:
                logger.info("[Stage2] 已完成9轮世界1~9巡检，阶段二完成")
                finish_stage_2()
                return

    logger.info("[Stage2] 完成")


# ============================================================
# Stage 3：传送门循环决斗
# ============================================================


def run_stage_3():
    if not start_stage(3):
        return

    handle_main_page_pre_actions()
    logger.info("[Stage3] 开始传送门")
    click_roi_center("传送门")

    while True:
        # enter_auto_duel 会统一处理：
        # 传送门人物界面_决斗 / 人物对话 / 卡组选择 / 自动决斗 / 物品不足。
        entry_result = enter_auto_duel(
            idle_timeout=None,
            orb_refill_is_resource=False,
            auto_duel_negative_is_exit=True,
        )

        if entry_result == ENTRY_AUTO_DUEL_NEGATIVE:
            logger.info("[Stage3] 检测到自动决斗负样本，切换到手动决斗流程")
            manual_entry_result = enter_auto_duel(
                idle_timeout=None,
                orb_refill_is_resource=False,
                manual_duel_start=True,
            )

            if manual_entry_result == ENTRY_NO_RESOURCE:
                logger.info("[Stage3] 手动决斗资源不足，等待返回主页面")
                wait_until_main_page(restart_on_activity=True)
                logger.info("[Stage3] 已回到主界面，阶段三完成")
                return

            if manual_entry_result != ENTRY_MANUAL_DUEL_STARTED:
                logger.info("[Stage3] 未进入手动决斗，阶段三结束")
                return

            play_stage_6_duel_until_victory()
            finish_result = wait_and_finish_duel(victory_already_visible=True)

            if finish_result == POST_PORTAL_PAGE:
                logger.info("[Stage3] 手动决斗结束，继续下一场")
                continue

            if finish_result == POST_MAIN_PAGE:
                logger.info("[Stage3] 手动决斗结束并回到主界面，阶段三完成")
                return

        if entry_result == ENTRY_NO_RESOURCE:
            logger.info("[Stage3] 检测到资源不足/决斗宝珠不足，等待返回主页面")
            wait_until_main_page(restart_on_activity=True)
            logger.info("[Stage3] 已回到主界面，阶段三完成")
            return

        if entry_result != ENTRY_AUTO_STARTED:
            logger.info("[Stage3] 未进入自动决斗，阶段三结束")
            return

        finish_result = wait_and_finish_duel()

        if finish_result == POST_PORTAL_PAGE:
            # 这是 Stage3 的正常连续挑战状态。
            # 不需要再返回主页面，也不需要重新点击“传送门”。
            # 下一轮 enter_auto_duel 会识别“传送门人物界面_决斗”并继续挑战。
            logger.info("[Stage3] 已回到传送门决斗界面，继续下一场")
            continue

        if finish_result == POST_MAIN_PAGE:
            logger.info("[Stage3] 已回到主界面，阶段三完成")
            return


# ============================================================
# Stage 4：竞技场校色对战循环
# ============================================================


STAGE4_POST_TERMINALS = (("校色对战决斗", POST_ARENA_DUEL_PAGE),)
STAGE4_TURN_END_ACTIONS = (
    "决斗进行中_我的回合选择_回合结束",
    "决斗进行中_我的回合选择_2以后回合结束",
)


def enter_stage_4_duel():
    while True:
        screen = capture_screen()

        if match_roi("校色对战决斗", screen):
            logger.info("[Stage4] 点击校色对战决斗")
            click_roi_center("校色对战决斗")
            return

        for marker_name in ("角色卡组对战标识", "角色卡组对战标识2"):
            if match_roi(marker_name, screen):
                logger.info("[Stage4] 点击%s", marker_name)
                click_roi_center(marker_name)
                break
        else:
            marker_name = None

        if marker_name is not None:
            continue

        if check_and_recover_network():
            continue

        time.sleep(POLL_INTERVAL)


def play_stage_4_duel_until_victory():
    while True:
        screen = capture_screen()

        if match_roi("决斗胜利_好", screen):
            logger.info("[Stage4] 检测到决斗胜利")
            return

        if match_roi("决斗进行中_返回", screen):
            logger.info("[Stage4] 点击决斗进行中_返回")
            click_roi_center("决斗进行中_返回")
            continue

        if not match_roi("决斗进行中_标识", screen):
            check_and_recover_network()
            time.sleep(POLL_INTERVAL)
            continue

        if match_roi("决斗进行中_对手回合", screen):
            logger.info("[Stage4] 对手回合，继续等待")
            time.sleep(POLL_INTERVAL)
            continue

        handled = False
        for action_name in STAGE4_TURN_END_ACTIONS:
            if match_roi(action_name, screen):
                logger.info("[Stage4] 点击回合结束：%s", action_name)
                click_roi_center(action_name)
                handled = True
                break

        if handled:
            continue

        if match_roi("决斗进行中_我的回合", screen) and match_roi("决斗进行中_我的回合选择", screen):
            logger.info("[Stage4] 点击我的回合选择")
            click_roi_center("决斗进行中_我的回合选择")
            continue

        if check_and_recover_network():
            continue

        logger.info("[Stage4] 决斗中未命中可点击按钮，执行通用推进点击")
        click_screen_top_fifth()

        time.sleep(POLL_INTERVAL)


def run_stage_4():
    if not start_stage(4):
        return

    handle_main_page_pre_actions()
    logger.info("[Stage4] 开始竞技场")
    click_roi_center("竞技场")

    while True:
        enter_stage_4_duel()
        play_stage_4_duel_until_victory()

        finish_result = wait_and_finish_duel(
            extra_terminals=STAGE4_POST_TERMINALS,
            victory_already_visible=True,
        )

        if finish_result == POST_ARENA_DUEL_PAGE:
            logger.info("[Stage4] 已回到校色对战决斗界面，继续下一场")
            continue

        if finish_result == POST_MAIN_PAGE:
            logger.info("[Stage4] 已回到主界面，阶段四完成")
            return

        logger.warning("[Stage4] 结算后进入非竞技场页面：%s，结束阶段四", finish_result)
        return


# ============================================================
# Stage 6：传送门手动决斗循环
# ============================================================


STAGE6_OWN_MONSTER_NEGATIVES = (
    "决斗中_怪物区_负样本1",
    "决斗中_怪物区_负样本2",
    "决斗中_怪物区_负样本3",
)
STAGE6_OPPONENT_MONSTER_NEGATIVES = (
    "决斗中_怪物区_对手_负样本1",
    "决斗中_怪物区_对手_负样本2",
    "决斗中_怪物区_对手_负样本3",
)


def drag_stage_6_monster_zone_parts():
    screen = capture_screen()
    roi = manager.get_scaled_rect("决斗中_怪物区", *screen.size)
    start_y = round(roi["y"] + roi["height"] / 2)
    end_y = max(0, round(start_y - roi["height"]))
    part_count = 4

    for index in range(1, part_count - 1):
        x = round(roi["x"] + roi["width"] * (index + 0.5) / part_count)
        logger.info("[Stage6] 怪物区第 %s/%s 份向上拖拽", index + 1, part_count)
        drag_between_points({"x": x, "y": start_y}, {"x": x, "y": end_y})

        screen = capture_screen()
        if click_if_match("决斗中_通常召唤", screen):
            time.sleep(4)
            continue
        if click_if_match("决斗中_发动效果", screen):
            time.sleep(4)
            continue

        logger.info("[Stage6] 未命中通常召唤/发动效果，执行通用推进点击")
        click_screen_top_fifth()


def stage_6_end_turn():
    click_if_match("决斗进行中_我的回合选择")
    if click_if_match("决斗进行中_我的回合选择_回合结束"):
        return
    click_if_match("决斗进行中_我的回合选择_2以后回合结束")


def stage_6_confirm_battle_error():
    if click_if_match("战斗进行中_发生倒退_确认"):
        logger.info("[Stage6] 检测到战斗错误确认弹窗，已点击确认")
        return True
    return False


def stage_6_battle_actions():
    logger.info("[Stage6] 执行固定攻击拖拽：1->1, 2->2, 3->3")
    for wait_seconds, (own_name, opponent_name) in zip(
        (7.0, 7.0, 2.0),
        zip(STAGE6_OWN_MONSTER_NEGATIVES, STAGE6_OPPONENT_MONSTER_NEGATIVES),
    ):
        screen = capture_screen()
        drag_between_points(
            roi_center(own_name, screen),
            roi_center(opponent_name, screen),
            wait_seconds=wait_seconds,
            distance_ratio=DRAG_DISTANCE_RATIO,
        )
        stage_6_confirm_battle_error()

    stage_6_end_turn()


def play_stage_6_duel_until_victory():
    while True:
        if stage_6_confirm_battle_error():
            continue

        screen = capture_screen()

        if match_roi("决斗胜利_好", screen):
            logger.info("[Stage6] 检测到决斗胜利")
            return

        if not match_roi("决斗进行中_标识", screen):
            if match_roi("超速决斗", screen):
                logger.info("[Stage6] 检测到超速决斗入口，点击并继续等待")
                click_roi_center("超速决斗")
                time.sleep(POLL_INTERVAL)
                continue
            check_and_recover_network()
            time.sleep(POLL_INTERVAL)
            continue

        if match_roi("决斗进行中_对手回合", screen):
            logger.info("[Stage6] 对手回合，继续等待")
            time.sleep(POLL_INTERVAL)
            continue

        if not match_roi("决斗进行中_我的回合选择", screen):
            if not check_and_recover_network():
                logger.info("[Stage6] 决斗中未命中我的回合选择，执行通用推进点击")
                click_screen_top_fifth()
            time.sleep(POLL_INTERVAL)
            continue

        logger.info("[Stage6] 我的回合，执行手动决斗流程")
        drag_stage_6_monster_zone_parts()

        click_if_match("决斗进行中_我的回合选择")
        if click_if_match("决斗进行中_我的回合选择_回合结束"):
            continue
        else:
            logger.info("[Stage6] 未检测到回合结束，尝试进入战斗阶段")

        if stage_6_confirm_battle_error():
            continue

        if click_if_match("决斗中_战斗"):
            stage_6_battle_actions()
        elif click_if_match("超速决斗", screen):
            logger.info("[Stage6] 检测到超速决斗按钮，点击并继续")
            click_roi_center("超速决斗")

        time.sleep(POLL_INTERVAL)


def run_stage_6():
    if not start_stage(6):
        return

    handle_main_page_pre_actions()
    logger.info("[Stage6] 开始传送门手动决斗")
    click_roi_center("传送门")

    while True:
        entry_result = enter_auto_duel(
            idle_timeout=None,
            orb_refill_is_resource=False,
            manual_duel_start=True,
        )

        if entry_result == ENTRY_NO_RESOURCE:
            logger.info("[Stage6] 检测到资源不足，等待返回主页面")
            wait_until_main_page(restart_on_activity=True)
            logger.info("[Stage6] 已回到主界面，阶段六完成")
            return

        if entry_result != ENTRY_MANUAL_DUEL_STARTED:
            logger.info("[Stage6] 未进入手动决斗，阶段六结束")
            return

        play_stage_6_duel_until_victory()
        finish_result = wait_and_finish_duel(victory_already_visible=True)

        if finish_result == POST_PORTAL_PAGE:
            logger.info("[Stage6] 已回到传送门决斗界面，继续下一场")
            continue

        if finish_result == POST_MAIN_PAGE:
            logger.info("[Stage6] 已回到主界面，阶段六完成")
            return


# ============================================================
# Stage 5：主页事件救援决斗循环
# ============================================================


STAGE5_POST_TERMINALS = (
    ("救援决斗2", POST_EVENT_DUEL_PAGE, "救援决斗2"),
    ("救援决斗1", POST_EVENT_DUEL_PAGE, "救援决斗1"),
    ("出现决斗", POST_EVENT_DUEL_PAGE, "出现决斗"),
)

STAGE5_PRE_ACTIONS = (
    ("救援决斗2", "救援决斗2"),
    ("救援决斗1", "救援决斗1"),
    ("出现决斗", "出现决斗"),
    *POST_DUEL_ACTIONS,
)


def click_stage_5_event_entry():
    wait_until_main_page(restart_on_activity=True)
    handle_main_page_pre_actions()
    logger.info("[Stage5] 点击主页事件入口")
    click_roi_center("主页事件入口")


def enter_stage_5_duel():
    while True:
        screen = capture_screen()

        if match_roi("救援决斗2", screen):
            logger.info("[Stage5] 点击救援决斗2")
            click_roi_center("救援决斗2")
            return

        if match_roi("救援决斗1", screen):
            logger.info("[Stage5] 点击救援决斗1")
            click_roi_center("救援决斗1")
            return

        if match_roi("出现决斗", screen):
            logger.info("[Stage5] 点击出现决斗")
            click_roi_center("出现决斗")
            return

        if is_main_page(screen, restart_on_activity=True):
            logger.info("[Stage5] 检测到主界面，重新进入主页事件")
            handle_main_page_pre_actions()
            click_roi_center("主页事件入口")
            continue

        if check_and_recover_network():
            continue

        time.sleep(POLL_INTERVAL)


def run_stage_5():
    if not start_stage(5):
        return

    click_stage_5_event_entry()
    enter_stage_5_duel()

    while True:
        entry_result = enter_auto_duel(
            idle_timeout=None,
            extra_pre_actions=STAGE5_PRE_ACTIONS,
        )

        if entry_result == ENTRY_NO_RESOURCE:
            logger.info("[Stage5] 检测到资源不足/决斗宝珠不足，等待返回主页面")
            wait_until_main_page(restart_on_activity=True)
            logger.info("[Stage5] 已回到主界面，阶段五完成")
            return

        if entry_result != ENTRY_AUTO_STARTED:
            logger.info("[Stage5] 未进入自动决斗，阶段五结束")
            return

        finish_result = wait_and_finish_duel(
            extra_terminals=STAGE5_POST_TERMINALS,
            include_default_terminals=False,
        )

        if finish_result == POST_EVENT_DUEL_PAGE:
            logger.info("[Stage5] 已点击救援/出现决斗入口，进入下一场前处理")
            continue

        logger.warning("[Stage5] 结算后进入非事件页面：%s，结束阶段五", finish_result)
        return


# ============================================================
# Stage 7：主页事件决斗之路循环
# ============================================================


STAGE7_POST_TERMINALS = (("活动_决斗之路", POST_DUEL_ROAD_PAGE),)
STAGE7_POST_ACTIONS = (
    ("活动_决斗之路_决斗结果_好", "活动_决斗之路_决斗结果_好"),
    ("活动_决斗之路_决斗结果_轮盘加成好", "活动_决斗之路_决斗结果_轮盘加成好"),
    ("活动_决斗之路_决斗结果_轮盘加成好1", "活动_决斗之路_决斗结果_轮盘加成好1"),
    ("活动_决斗之路_决斗结果_轮盘加成倍率好", "活动_决斗之路_决斗结果_轮盘加成倍率好"),
)


def click_stage_7_action(action_name):
    action_clicked = False

    while True:
        screen = capture_screen()

        if match_roi(action_name, screen):
            logger.info("[Stage7] 点击%s", action_name)
            click_roi_center(action_name)
            action_clicked = True
            continue

        if action_clicked:
            logger.info("[Stage7] %s 已消失，继续后续流程", action_name)
            return

        if match_roi("人物对话界面识别", screen):
            logger.info("[Stage7] 人物对话界面识别 -> 剧情_下一步")
            click_roi_center("剧情_下一步")
            continue

        if check_and_recover_network():
            continue

        time.sleep(POLL_INTERVAL)


def run_stage_7():
    if not start_stage(7):
        return

    handle_main_page_pre_actions()
    logger.info("[Stage7] 点击主页事件入口")
    click_roi_center("主页事件入口")

    while True:
        click_stage_7_action("活动_决斗之路")
        click_stage_7_action("活动_决斗之路_决斗")
        click_stage_7_action("活动_决斗之路_决斗_困难")

        entry_result = enter_auto_duel(
            idle_timeout=None,
            repeat_auto_duel_click_until_hidden=True,
        )

        if entry_result == ENTRY_NO_RESOURCE:
            logger.info("[Stage7] 检测到资源不足/决斗宝珠不足，等待返回主页面")
            wait_until_main_page(restart_on_activity=True)
            logger.info("[Stage7] 已回到主界面，阶段七完成")
            return

        if entry_result != ENTRY_AUTO_STARTED:
            logger.info("[Stage7] 未进入自动决斗，阶段七结束")
            return

        finish_result = wait_and_finish_duel(
            extra_terminals=STAGE7_POST_TERMINALS,
            include_default_terminals=False,
            extra_actions=STAGE7_POST_ACTIONS,
        )

        if finish_result == POST_DUEL_ROAD_PAGE:
            logger.info("[Stage7] 已回到决斗之路页面，继续下一场")
            continue

        logger.warning("[Stage7] 结算后进入非决斗之路页面：%s，结束阶段七", finish_result)
        return


# ============================================================
# Stage 0：保留原有组合执行入口
# ============================================================


def shutdown_windows():
    logger.info("[Stage0] 两轮完成，30秒后关闭 Windows；按 Ctrl+C 取消，请保存工作")
    time.sleep(30)
    subprocess.run(["shutdown", "/s", "/t", "0"], check=True, timeout=15)


def run_stage_0():
    for round_number in range(1, 3):
        logger.info("[Stage0] 开始第%s轮：阶段1 → 阶段2 → 阶段4", round_number)

        run_stage_until_no_restart(1, run_stage_1)
        run_stage_until_no_restart(2, run_stage_2)
        run_stage_until_no_restart(4, run_stage_4)

        if round_number < 2:
            logger.info("[Stage0] 第1轮完成，等待5分钟后开始第2轮")
            time.sleep(5 * 60)

    # shutdown_windows()


# ============================================================
# CLI
# ============================================================
# ============================================================
# CLI / 交互菜单
# ============================================================


def wait_for_any_key(message="请按任意键返回阶段选择菜单..."):
    """Windows 下真正等待任意键；其他环境回退到按回车。"""
    print()
    print(message, end="", flush=True)

    try:
        import msvcrt

        msvcrt.getwch()
        print()
    except ImportError:
        input()


def select_stage():
    """循环读取 0/1/2/3/4/5/6/7；输入 q/quit/exit 可退出程序。"""
    while True:
        try:
            value = input("Select stage [0/1/2/3/4/5/6/7] (q=退出): ").strip().lower()
        except EOFError:
            return None

        if value in {"q", "quit", "exit"}:
            return None

        if value in {"0", "1", "2", "3", "4", "5", "6", "7"}:
            return int(value)

        print("请输入 0、1、2、3、4、5、6、7，或 q 退出。")


def run_selected_stage(stage):
    """
    执行一次所选阶段。

    无论正常结束、业务提前结束、手动 Ctrl+C，还是运行异常，
    都不会直接退出 Python 进程；调用方可以返回阶段选择菜单。
    """
    stage_map = {
        0: run_stage_0,
        1: run_stage_1,
        2: run_stage_2,
        3: run_stage_3,
        4: run_stage_4,
        5: run_stage_5,
        6: run_stage_6,
        7: run_stage_7,
    }

    try:
        run_stage_until_no_restart(stage, stage_map[stage])
        logger.info("[Menu] Stage%s 本次执行结束", stage)
        return True

    except KeyboardInterrupt:
        logger.info("[Menu] Stage%s 已手动停止", stage)
        return False

    except SystemExit as error:
        # 网络恢复10次仍失败等旧逻辑会抛 SystemExit。
        # 这里拦截，避免整个程序退出，让用户回到阶段菜单重新选择。
        message = str(error) or "脚本请求终止当前阶段"
        logger.error("[Menu] Stage%s 执行失败：%s", stage, message)
        print(f"执行失败：{message}")
        return False

    except Exception as error:
        # 包括 ADB、ROI、模板、文件、子进程等运行错误。
        logger.exception("[Menu] Stage%s 执行失败：%s", stage, error)
        print(f"执行失败：{error}")
        return False


def main():
    global ADB, DEVICE, device_is_explicit, manager

    parser = argparse.ArgumentParser(
        description="独立运行决斗链接挂机阶段；运行结束/失败后自动返回阶段选择菜单"
    )
    # stage 改为可选：
    # - 直接运行 duel_stages.py -> 进入菜单
    # - duel_stages.py 1 -> 先运行 Stage1，结束后仍返回菜单
    parser.add_argument("stage", nargs="?", type=int, choices=(0, 1, 2, 3, 4, 5, 6, 7))
    parser.add_argument("--adb", default=ADB)
    parser.add_argument("--device", help="ADB 设备序列号；默认自动发现在线设备")
    parser.add_argument("--db", type=Path, default=DB)
    parser.add_argument(
        "--once",
        action="store_true",
        help="执行指定阶段后退出，不等待按键或进入交互菜单",
    )
    args = parser.parse_args()

    if args.once and args.stage is None:
        parser.error("--once requires a stage number")

    ADB = args.adb
    DEVICE = args.device
    device_is_explicit = args.device is not None
    manager = ROIManager(args.db)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(filename)s:%(lineno)d] %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(LOG_FILE, mode="w", encoding="utf-8"),
        ],
        force=True,
    )

    wait_until_device_ready()

    if args.once:
        return 0 if run_selected_stage(args.stage) else 1

    pending_stage = args.stage

    while True:
        if pending_stage is None:
            stage = select_stage()
            if stage is None:
                logger.info("已退出")
                return
        else:
            stage = pending_stage
            pending_stage = None

        run_selected_stage(stage)

        # 正常结束和失败都停在这里，按任意键后重新显示 0/1/2/3 菜单。
        wait_for_any_key()


if __name__ == "__main__":
    raise SystemExit(main() or 0)
