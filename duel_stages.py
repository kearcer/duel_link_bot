from __future__ import annotations

import argparse
import atexit
from contextlib import contextmanager
import ctypes
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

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
DUEL_VICTORY_INITIAL_WAIT = 24.0
DUEL_VICTORY_POLL_INTERVAL = 8.0
DRAG_WAIT_SECONDS = 2.0
DRAG_DISTANCE_RATIO = 0.25

MAIN_ROIS = ("传送门", "竞技场", "商店", "决斗工作室")
NETWORK_ROI = "没有发现网络链接_重启"
GOOGLE_PLAY_CRASH_ROI = "谷歌商店意外停止_关闭应用"
PREFERRED_FARM_DECK_NAME = "融合挂机"
RUSH_DUEL_WORLD_KEYWORDS = ("SEVENS", "GORUSH", "GO RUSH", "RUSH")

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
POST_ARENA_HUB_PAGE = "ARENA_HUB_PAGE"
POST_STAGE4_FINISHED = "STAGE4_FINISHED"
POST_EVENT_DUEL_PAGE = "EVENT_DUEL_PAGE"
POST_DUEL_ROAD_PAGE = "DUEL_ROAD_PAGE"

APP_VERSION = "2.0.0"

STAGE_METADATA: dict[int, dict[str, Any]] = {
    1: {
        "id": 1,
        "name": "路人自动决斗",
        "short_name": "路人",
        "category": "standard",
        "description": "主页清理路人，直到无资源",
    },
    2: {
        "id": 2,
        "name": "传奇决斗者世界",
        "short_name": "世界",
        "category": "standard",
        "description": "世界1~9巡检，9轮×9世界",
    },
    3: {
        "id": 3,
        "name": "传送门循环决斗",
        "short_name": "传送门",
        "category": "standard",
        "description": "自动决斗，负样本切手动",
    },
    4: {
        "id": 4,
        "name": "竞技场校色对战",
        "short_name": "竞技场",
        "category": "standard",
        "description": "角色卡组对战循环",
    },
    6: {
        "id": 6,
        "name": "传送门手动决斗",
        "short_name": "手动门",
        "category": "standard",
        "description": "Stage 3 简化手动版，怪物拖拽",
    },
    5: {
        "id": 5,
        "name": "主页事件救援决斗",
        "short_name": "救援",
        "category": "activity",
        "description": "救援/出现决斗自动进入",
    },
    7: {
        "id": 7,
        "name": "主页事件决斗之路",
        "short_name": "决斗之路",
        "category": "activity",
        "description": "困难副本与轮盘多倍结算",
    },
}

STANDARD_STAGE_IDS = (1, 2, 3, 4, 6)
ACTIVITY_STAGE_IDS = (5, 7)
ALL_STAGE_IDS = (*STANDARD_STAGE_IDS, *ACTIVITY_STAGE_IDS)

manager = ROIManager(DB)
matcher = TemplateMatcher()
logger = logging.getLogger(__name__)
network_recoveries = 0
device_is_explicit = False

# 全局可配置运行开关（UI 与 CLI 共享）
AUTO_NETWORK_RECOVERY = True
MAX_NETWORK_RECOVERIES = 10
ENABLE_AUTO_DUEL_NEGATIVE_CHECK = True
ENABLE_AUTO_CHARACTER_SWITCH = True
ENABLE_STARTUP_FUSION_DECK_SETUP = False
ENABLE_POST_STAGE_MISSION_COLLECT = True
ADB_CONNECT_ENDPOINTS_OVERRIDE: tuple[str, ...] | None = None

_LAST_DUEL_MAX_LOCK = threading.Lock()
_last_duel_character_maxed = False
_fusion_decks_configured_once = False
_fusion_deck_setup_lock = threading.Lock()

# 线程安全的运行控制与实时状态观测
RUNTIME_MUTEX_NAME = "Local\\DuelLinkBot_StageRunner"
_runtime_lock_thread = threading.RLock()
_runtime_lock_depth = 0
_runtime_mutex_handle: Any = None

_stop_event = threading.Event()
_pause_event = threading.Event()
_observer_lock = threading.Lock()
_observers: dict[str, Callable[..., Any] | None] = {
    "on_status": None,
    "on_screen": None,
    "on_match": None,
    "on_click": None,
}
_runtime_state: dict[str, Any] = {
    "mode_text": "待机",
    "stage_id": None,
    "stage_label": "未运行",
    "run_state": "idle",
    "round_current": 0,
    "round_total": 0,
    "step_current": 0,
    "step_total": 0,
    "network_recoveries": 0,
    "max_network_recoveries": MAX_NETWORK_RECOVERIES,
    "state_machine": "IDLE -> 就绪",
}


class RestartCurrentStage(Exception):
    pass


class StopRequested(Exception):
    pass


def _subprocess_kwargs() -> dict[str, Any]:
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def set_runtime_observers(
    *,
    on_status: Callable[[dict[str, Any]], None] | None = None,
    on_screen: Callable[[Any], None] | None = None,
    on_match: Callable[[dict[str, Any]], None] | None = None,
    on_click: Callable[[dict[str, Any]], None] | None = None,
) -> None:
    with _observer_lock:
        _observers["on_status"] = on_status
        _observers["on_screen"] = on_screen
        _observers["on_match"] = on_match
        _observers["on_click"] = on_click


def _emit(event_name: str, payload: Any) -> None:
    with _observer_lock:
        callback = _observers.get(event_name)
    if callback is not None:
        try:
            callback(payload)
        except Exception:
            pass


def update_runtime_state(**fields: Any) -> None:
    with _observer_lock:
        _runtime_state.update(fields)
        _runtime_state["network_recoveries"] = network_recoveries
        _runtime_state["max_network_recoveries"] = MAX_NETWORK_RECOVERIES
        snapshot = dict(_runtime_state)
    _emit("on_status", snapshot)


def get_runtime_state() -> dict[str, Any]:
    with _observer_lock:
        return dict(_runtime_state)


def set_state_machine(text: str) -> None:
    update_runtime_state(state_machine=text)


def reset_execution_control() -> None:
    _stop_event.clear()
    _pause_event.clear()


def request_stop() -> None:
    _stop_event.set()
    _pause_event.clear()
    update_runtime_state(run_state="stopping", state_machine="STOPPING -> 正在停止")


def request_pause() -> None:
    if not _stop_event.is_set():
        _pause_event.set()
        update_runtime_state(run_state="paused")


def request_resume() -> None:
    _pause_event.clear()
    if not _stop_event.is_set():
        update_runtime_state(run_state="running")


def is_paused() -> bool:
    return _pause_event.is_set()


def is_stop_requested() -> bool:
    return _stop_event.is_set()


def acquire_runtime_lock(name: str = RUNTIME_MUTEX_NAME) -> None:
    """Acquire a process-wide single-instance lock (re-entrant within this process)."""
    global _runtime_lock_depth, _runtime_mutex_handle

    with _runtime_lock_thread:
        if _runtime_lock_depth == 0 and os.name == "nt":
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            handle = kernel32.CreateMutexW(None, False, name)
            if not handle:
                raise OSError(ctypes.get_last_error(), "CreateMutexW failed")
            if ctypes.get_last_error() == 183:
                kernel32.CloseHandle(handle)
                raise RuntimeError(
                    "已有另一个 DuelLinkBot 实例正在运行，已阻止双开并发（避免抢控模拟器与放大磁盘 IO）。"
                )
            _runtime_mutex_handle = handle
        _runtime_lock_depth += 1


def release_runtime_lock(force: bool = False) -> None:
    """Release the process-wide single-instance lock when depth reaches zero."""
    global _runtime_lock_depth, _runtime_mutex_handle

    with _runtime_lock_thread:
        if force:
            _runtime_lock_depth = 0
        elif _runtime_lock_depth > 0:
            _runtime_lock_depth -= 1

        if _runtime_lock_depth == 0 and _runtime_mutex_handle is not None:
            if os.name == "nt":
                ctypes.windll.kernel32.CloseHandle(_runtime_mutex_handle)
            _runtime_mutex_handle = None


atexit.register(release_runtime_lock, True)


@contextmanager
def runtime_execution_lock(name: str = RUNTIME_MUTEX_NAME):
    acquire_runtime_lock(name)
    try:
        yield
    finally:
        release_runtime_lock()


def check_execution_control() -> None:
    if _stop_event.is_set():
        raise StopRequested("用户请求停止执行")

    if _pause_event.is_set():
        update_runtime_state(run_state="paused")
        while _pause_event.is_set():
            if _stop_event.is_set():
                raise StopRequested("用户请求停止执行")
            time.sleep(0.1)
        update_runtime_state(run_state="running")


def interruptible_sleep(
    seconds: float,
    on_tick: Callable[[float], None] | None = None,
) -> None:
    remaining = max(0.0, float(seconds))
    last_tick_report = -1
    while remaining > 0:
        check_execution_control()
        if on_tick is not None:
            whole = int(remaining)
            if whole != last_tick_report:
                last_tick_report = whole
                on_tick(remaining)
        step = min(0.1, remaining)
        time.sleep(step)
        remaining -= step
    check_execution_control()


def format_stage_label(stage_id: int) -> str:
    meta = STAGE_METADATA.get(stage_id)
    if meta:
        return f"Stage {stage_id} | {meta['name']}"
    return f"Stage {stage_id}"


def configure_runtime(
    *,
    adb: str | None = None,
    device: str | None = None,
    device_explicit: bool | None = None,
    db: str | Path | None = None,
    adb_connect_endpoints: tuple[str, ...] | list[str] | None = None,
    auto_network_recovery: bool | None = None,
    max_network_recoveries: int | None = None,
    enable_auto_duel_negative_check: bool | None = None,
    auto_character_switch: bool | None = None,
    startup_fusion_deck_setup: bool | None = None,
    collect_missions: bool | None = None,
) -> None:
    global ADB, DEVICE, device_is_explicit, DB, manager
    global AUTO_NETWORK_RECOVERY, MAX_NETWORK_RECOVERIES, ENABLE_AUTO_DUEL_NEGATIVE_CHECK
    global ENABLE_AUTO_CHARACTER_SWITCH, ENABLE_STARTUP_FUSION_DECK_SETUP
    global ENABLE_POST_STAGE_MISSION_COLLECT, ADB_CONNECT_ENDPOINTS_OVERRIDE

    if adb is not None:
        ADB = str(adb)
    if device is not None or device_explicit is False:
        DEVICE = device or None
    if device_explicit is not None:
        device_is_explicit = bool(device_explicit)
    if db is not None:
        DB = Path(db)
        manager = ROIManager(DB)
    if adb_connect_endpoints is not None:
        ADB_CONNECT_ENDPOINTS_OVERRIDE = tuple(
            ep.strip() for ep in adb_connect_endpoints if ep and ep.strip()
        )
    if auto_network_recovery is not None:
        AUTO_NETWORK_RECOVERY = bool(auto_network_recovery)
    if max_network_recoveries is not None:
        MAX_NETWORK_RECOVERIES = max(1, int(max_network_recoveries))
    if enable_auto_duel_negative_check is not None:
        ENABLE_AUTO_DUEL_NEGATIVE_CHECK = bool(enable_auto_duel_negative_check)
    if auto_character_switch is not None:
        ENABLE_AUTO_CHARACTER_SWITCH = bool(auto_character_switch)
    if startup_fusion_deck_setup is not None:
        ENABLE_STARTUP_FUSION_DECK_SETUP = bool(startup_fusion_deck_setup)
    if collect_missions is not None:
        ENABLE_POST_STAGE_MISSION_COLLECT = bool(collect_missions)


# ============================================================
# ADB / 截图 / ROI 基础能力
# ============================================================


def _ensure_adb_executable_exists() -> None:
    if ("\\" in ADB or "/" in ADB or Path(ADB).drive) and not Path(ADB).is_file():
        raise RuntimeError(f"ADB 可执行文件不可访问（所在磁盘可能已掉线）：{ADB}")


def list_adb_device_rows():
    _ensure_adb_executable_exists()
    output = subprocess.check_output(
        [ADB, "devices"], text=True, timeout=15, **_subprocess_kwargs()
    )
    return [
        (parts[0], parts[1])
        for line in output.splitlines()[1:]
        if len(parts := line.split()) >= 2
    ]


def list_adb_devices():
    return [serial for serial, state in list_adb_device_rows() if state == "device"]


def adb_connect_targets():
    if ADB_CONNECT_ENDPOINTS_OVERRIDE is not None:
        return ADB_CONNECT_ENDPOINTS_OVERRIDE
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
        **_subprocess_kwargs(),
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
            **_subprocess_kwargs(),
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
    _ensure_adb_executable_exists()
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
            **_subprocess_kwargs(),
        )
        logger.info("ADB connect %s：%s", DEVICE, (result.stdout or result.stderr or "").strip())
        rows = list_adb_device_rows()
        if any(serial == DEVICE and state == "device" for serial, state in rows):
            return DEVICE

    raise RuntimeError(f"指定 ADB 设备未在线：{DEVICE}；{format_device_error(rows)}")


def wait_until_device_ready():
    while True:
        check_execution_control()
        try:
            device = ensure_explicit_device_ready() if device_is_explicit else resolve_device()
            logger.info("ADB 设备已就绪：%s", device)
            return device
        except (OSError, subprocess.SubprocessError, RuntimeError) as error:
            logger.warning("ADB 设备未就绪，5秒后重试：%s", error)
            interruptible_sleep(5)


def _run_adb_once(device, args, *, capture_output=False, timeout=15):
    _ensure_adb_executable_exists()
    command = [ADB, "-s", device, *args]
    if capture_output:
        return subprocess.check_output(command, timeout=timeout, **_subprocess_kwargs())
    subprocess.run(command, check=True, timeout=timeout, **_subprocess_kwargs())
    return None


def _reconnect_adb_device(previous_device):
    global DEVICE

    if previous_device and ":" in previous_device:
        for subcmd in ("disconnect", "connect"):
            try:
                subprocess.run(
                    [ADB, subcmd, previous_device],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=5,
                    **_subprocess_kwargs(),
                )
            except (OSError, subprocess.SubprocessError):
                pass

    if device_is_explicit:
        try:
            ensure_explicit_device_ready()
        except (OSError, subprocess.SubprocessError, RuntimeError):
            pass
        return

    DEVICE = None
    try:
        resolve_device()
        if previous_device and DEVICE != previous_device:
            logger.warning("ADB 设备已变更：%s -> %s，正在重试", previous_device, DEVICE)
    except (OSError, subprocess.SubprocessError, RuntimeError):
        DEVICE = previous_device


def run_adb(*args, capture_output=False, max_attempts=3, timeout=15):
    global DEVICE

    for attempt in range(1, max_attempts + 1):
        check_execution_control()
        if not DEVICE:
            resolve_device()

        previous_device = DEVICE
        try:
            return _run_adb_once(
                DEVICE, args, capture_output=capture_output, timeout=timeout
            )
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as error:
            if attempt >= max_attempts:
                raise
            logger.warning(
                "ADB 命令执行异常（%s/%s），正在重连设备 %s 后重试：%s",
                attempt,
                max_attempts,
                previous_device,
                error,
            )
            _reconnect_adb_device(previous_device)
            interruptible_sleep(2)


_LAST_SCREEN_SIZE: tuple[int, int] | None = None


def _resolve_screen_size(screen=None) -> tuple[int, int]:
    if screen is not None:
        return screen.size
    if _LAST_SCREEN_SIZE is not None:
        return _LAST_SCREEN_SIZE
    return capture_screen().size


def capture_screen(emit_observer=True, max_attempts=3):
    global _LAST_SCREEN_SIZE
    from io import BytesIO
    from PIL import Image

    last_error = None
    for attempt in range(1, max_attempts + 1):
        check_execution_control()
        try:
            raw = run_adb("exec-out", "screencap", "-p", capture_output=True)
            image = Image.open(BytesIO(raw)).convert("RGB")
            _LAST_SCREEN_SIZE = image.size
            if emit_observer:
                _emit("on_screen", image)
            return image
        except (OSError, EOFError) as error:
            last_error = error
            if attempt >= max_attempts:
                raise
            logger.warning(
                "截图解析失败（%s/%s），正在重试：%s", attempt, max_attempts, error
            )
            interruptible_sleep(1)
    raise last_error


def match_roi(name, screen=None):
    check_execution_control()
    logger.info("[Match] 正在匹配：%s", name, stacklevel=2)

    config = manager.load(name)
    threshold = float(
        config.get("matcher", {}).get("threshold", config.get("threshold", 0.85))
    )

    if not 0 <= threshold <= 1:
        raise ValueError(f"{name}: threshold must be between 0 and 1")

    if screen is None:
        screen = capture_screen()

    result = matcher.match(
        screen,
        manager.path(name) / "roi.png",
        config,
        threshold,
        render_preview=False,
    )
    matched = bool(result["matched"])
    score = float(result.get("score", 0.0))
    best_loc = result.get("best_location") or {"x": 0, "y": 0}
    tpl_size = result.get("template_size") or {"width": 0, "height": 0}
    _emit(
        "on_match",
        {
            "name": name,
            "matched": matched,
            "score": score,
            "threshold": threshold,
            "rect": {
                "x": int(best_loc["x"]),
                "y": int(best_loc["y"]),
                "width": int(tpl_size["width"]),
                "height": int(tpl_size["height"]),
            },
            "click_point": result.get("click_point"),
            "screen_size": screen.size,
            "timestamp": time.time(),
        },
    )

    logger.info(
        "[Match] 匹配结果：%s — %s (得分: %.2f / 阈值: %.2f)",
        name,
        "成功" if matched else "失败",
        score,
        threshold,
        stacklevel=2,
    )
    return matched


def click_roi_center(name, screen=None, wait_seconds=POLL_INTERVAL):
    check_execution_control()
    screen_size = _resolve_screen_size(screen)
    roi = manager.get_scaled_rect(name, *screen_size)
    x = round(roi["x"] + roi["width"] / 2)
    y = round(roi["y"] + roi["height"] / 2)

    if not (0 <= x < screen_size[0] and 0 <= y < screen_size[1]):
        raise ValueError(f"{name}: ROI center is outside the screenshot")

    logger.info("[Click] 点击坐标 (%s, %s) -> %s", x, y, name, stacklevel=2)
    _emit(
        "on_click",
        {
            "name": name,
            "x": x,
            "y": y,
            "rect": roi,
            "screen_size": screen_size,
            "timestamp": time.time(),
        },
    )
    run_adb("shell", "input", "tap", str(x), str(y))
    if wait_seconds > 0:
        interruptible_sleep(wait_seconds)


def roi_center(name, screen=None):
    if screen is None:
        screen = capture_screen()

    roi = manager.get_scaled_rect(name, *screen.size)
    return {
        "x": round(roi["x"] + roi["width"] / 2),
        "y": round(roi["y"] + roi["height"] / 2),
    }


def drag_between_points(start, end, duration_ms=500, wait_seconds=DRAG_WAIT_SECONDS, distance_ratio=1.0):
    check_execution_control()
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
    interruptible_sleep(wait_seconds)


def click_if_match(name, screen=None):
    if screen is None:
        screen = capture_screen()
    if match_roi(name, screen):
        click_roi_center(name, screen)
        return True
    return False


def click_screen_top_fifth(screen=None):
    """点击图像上五分之一处的正中间。仅在结算阶段作为通用推进点击使用。"""
    check_execution_control()
    screen_width, screen_height = _resolve_screen_size(screen)
    x = screen_width // 2
    y = screen_height // 5
    logger.info("[Click] 点击坐标 (%s, %s) -> 屏幕顶部五分之一处", x, y, stacklevel=2)
    _emit(
        "on_click",
        {
            "name": "屏幕顶部五分之一处",
            "x": x,
            "y": y,
            "rect": None,
            "screen_size": (screen_width, screen_height),
            "timestamp": time.time(),
        },
    )
    run_adb(
        "shell",
        "input",
        "tap",
        str(x),
        str(y),
    )
    interruptible_sleep(POLL_INTERVAL)


# ============================================================
# 页面状态 / 网络恢复
# ============================================================


def handle_main_page_activity_legend(screen=None):
    if screen is None:
        screen = capture_screen()

    if match_roi("出现信息", screen):
        logger.info("[MainPage] 出现信息 -> 出现信息_关闭")
        click_roi_center("出现信息_关闭", screen)
        screen = capture_screen()

    if not match_roi("活动传奇决斗者出现", screen):
        return False

    logger.info("[MainPage] 活动传奇决斗者出现 -> 活动传奇决斗者出现")
    click_roi_center("活动传奇决斗者出现", screen)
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


def _find_centered_blue_button_band(screen, base_y1: int, base_y2: int):
    """Find a centered blue modal button in [base_y1, base_y2] and return (band_y1, band_y2, blue_ratio) in base coords."""
    import numpy as np

    crop = _crop_base_box(screen, 220, base_y1, 500, base_y2)
    if crop.size == 0:
        return None
    blue_diff = crop[:, :, 2].astype("int16") - crop[:, :, 0].astype("int16")
    blue_mask = (blue_diff >= 55) & (crop[:, :, 2] >= 110)
    row_ratio = blue_mask.mean(axis=1)
    scale_y = 1280.0 / max(1, screen.height)

    ys = np.where(row_ratio >= 0.35)[0]
    if len(ys) == 0:
        return None
    band_y1 = base_y1 + int(round(ys[0] * scale_y))
    band_y2 = base_y1 + int(round(ys[-1] * scale_y))
    if (band_y2 - band_y1) < 40 or (len(ys) * scale_y) < 35:
        return None
    band_blue_ratio = float(blue_mask[ys[0] : ys[-1] + 1].mean())
    return band_y1, band_y2, band_blue_ratio


def _dismiss_unexpected_close_modal(screen) -> bool:
    """Detect centered blue modal confirm/close buttons (e.g. 关闭, 收取奖励/好, 活动得分好) and dismiss them."""
    if screen is None:
        return False

    modal_title_keywords = (
        "收取奖励",
        "已领取",
        "领取物品",
        "奖励",
        "通知",
        "提示",
        "宝箱",
        "SCORE",
        "ITEMGET",
        "获得活动分数",
        "活动分数",
        "活动得分",
        "对手的LP",
        "保存重放",
        "决斗结果",
        "你赢了",
        "你输了",
    )

    for ry1, ry2 in ((735, 940), (1100, 1255)):
        band = _find_centered_blue_button_band(screen, ry1, ry2)
        if band is None:
            continue
        band_y1, band_y2, blue_ratio = band
        if blue_ratio < 0.25:
            continue

        tap_y = (band_y1 + band_y2) // 2
        btn_y1 = max(ry1, band_y1 - 8)
        btn_y2 = min(ry2, band_y2 + 8)
        crop = _crop_base_box(screen, 180, btn_y1, 540, btn_y2)

        for txt, _, _ in _ocr_crop_lines(crop, upscale=2):
            normalized = txt.replace(" ", "").strip()
            if normalized in ("关闭", "关闲", "好", "确认", "确定"):
                _tap_base_point(
                    screen,
                    360,
                    tap_y,
                    f"关闭未知弹窗({normalized})",
                    log_prefix="Modal",
                )
                return True

        if ry1 == 1100 and blue_ratio >= 0.30:
            left_margin = _crop_base_box(screen, 60, 1125, 185, 1185)
            right_margin = _crop_base_box(screen, 535, 1125, 660, 1185)
            btn_center = _crop_base_box(screen, 280, btn_y1, 440, btn_y2)
            left_white = ((left_margin[:, :, 0] > 220) & (left_margin[:, :, 1] > 220) & (left_margin[:, :, 2] > 220)).mean()
            right_white = ((right_margin[:, :, 0] > 220) & (right_margin[:, :, 1] > 220) & (right_margin[:, :, 2] > 220)).mean()
            center_white = ((btn_center[:, :, 0] > 210) & (btn_center[:, :, 1] > 210) & (btn_center[:, :, 2] > 210)).mean()
            if left_white >= 0.70 and right_white >= 0.70 and 0.02 <= center_white <= 0.35:
                _tap_base_point(
                    screen,
                    360,
                    tap_y,
                    "关闭白框底部蓝键弹窗(好)",
                    log_prefix="Modal",
                )
                return True

        hdr_y1 = 260 if ry1 == 735 else 80
        hdr_y2 = max(hdr_y1 + 40, band_y1 - 5)
        header_crop = _crop_base_box(screen, 80, hdr_y1, 640, hdr_y2)
        header_text = "".join(
            t.replace(" ", "") for t, _, _ in _ocr_crop_lines(header_crop, upscale=2)
        )
        matched_kw = next((kw for kw in modal_title_keywords if kw in header_text), None)
        if matched_kw:
            if ry1 == 735:
                lm = _crop_base_box(screen, 70, max(ry1, tap_y - 20), 175, min(ry2, tap_y + 20))
                rm = _crop_base_box(screen, 545, max(ry1, tap_y - 20), 650, min(ry2, tap_y + 20))
                lw = ((lm[:, :, 0] > 210) & (lm[:, :, 1] > 210) & (lm[:, :, 2] > 210)).mean()
                rw = ((rm[:, :, 0] > 210) & (rm[:, :, 1] > 210) & (rm[:, :, 2] > 210)).mean()
                if lw < 0.50 or rw < 0.50:
                    continue
            _tap_base_point(
                screen,
                360,
                tap_y,
                f"关闭奖励弹窗({matched_kw})",
                log_prefix="Modal",
            )
            return True
    return False


def _dismiss_android_anr_dialog(screen) -> bool:
    """Detect Android '没有响应 -> 等待/关闭应用' dialog without OCR overhead on normal frames."""
    if screen is None:
        return False

    crop = _crop_base_box(screen, 120, 480, 600, 740)
    c_min = crop.min(axis=2)
    c_max = crop.max(axis=2)
    dark_gray_ratio = ((c_max - c_min <= 14) & (crop[:, :, 0] >= 25) & (crop[:, :, 0] <= 70)).mean()
    if dark_gray_ratio < 0.70:
        return False

    lines = _ocr_crop_lines(crop, upscale=2)
    compact = "".join(t.replace(" ", "") for t, _, _ in lines)
    if "没有响应" not in compact:
        return False

    for txt, _, cy in lines:
        if "等待" in txt.replace(" ", ""):
            base_y = 480 + cy / 2.0
            _tap_base_point(screen, 260, base_y, "点击ANR弹窗等待", log_prefix="Recovery")
            interruptible_sleep(3.0)
            return True

    _tap_base_point(screen, 260, 700, "点击ANR弹窗默认位置(等待)", log_prefix="Recovery")
    interruptible_sleep(3.0)
    return True


def check_and_recover_network(screen=None):
    global network_recoveries

    check_execution_control()
    recovered = False
    cur_screen = screen

    while True:
        check_execution_control()
        if cur_screen is None:
            cur_screen = capture_screen()

        if match_roi(GOOGLE_PLAY_CRASH_ROI, cur_screen):
            logger.info("[Recovery] 检测到谷歌商店意外停止，点击关闭应用")
            set_state_machine("RECOVERY -> 关闭谷歌商店崩溃弹窗")
            click_roi_center(GOOGLE_PLAY_CRASH_ROI, cur_screen)
            recovered = True
            cur_screen = None
            continue

        if _dismiss_android_anr_dialog(cur_screen):
            recovered = True
            cur_screen = None
            continue

        if not AUTO_NETWORK_RECOVERY:
            return recovered

        if not match_roi(NETWORK_ROI, cur_screen):
            return recovered

        if network_recoveries >= MAX_NETWORK_RECOVERIES:
            raise SystemExit(
                f"[Network] 累计恢复{MAX_NETWORK_RECOVERIES}次后仍存在网络异常，终止执行"
            )

        network_recoveries += 1
        update_runtime_state(
            network_recoveries=network_recoveries,
            state_machine=f"NETWORK_RECOVERY -> 恢复 {network_recoveries}/{MAX_NETWORK_RECOVERIES}",
        )
        logger.info(
            "[Network] 检测到网络异常，恢复 %s/%s",
            network_recoveries,
            MAX_NETWORK_RECOVERIES,
        )

        click_roi_center(NETWORK_ROI, cur_screen, wait_seconds=10)
        click_roi_center(NETWORK_ROI, cur_screen)
        recovered = True
        cur_screen = None


def wait_until_match(name):
    while True:
        screen = capture_screen()
        if match_roi(name, screen):
            return
        check_and_recover_network(screen)
        interruptible_sleep(POLL_INTERVAL)


def wait_until_main_page(restart_on_activity=False):
    set_state_machine("WAIT_MAIN_PAGE -> 等待返回主界面")
    while True:
        check_execution_control()
        screen = capture_screen()

        if match_roi("战斗结束_好友列表_取消", screen):
            logger.info("[MainPage] 战斗结束_好友列表_取消 -> 战斗结束_好友列表_取消")
            click_roi_center("战斗结束_好友列表_取消", screen)
            continue

        if match_roi("查看无名决斗者卡组_取消", screen):
            logger.info("[MainPage] 查看无名决斗者卡组_取消 -> 查看无名决斗者卡组_取消")
            click_roi_center("查看无名决斗者卡组_取消", screen)
            continue

        if _dismiss_unexpected_close_modal(screen):
            continue

        if is_main_page(screen, restart_on_activity=restart_on_activity):
            set_state_machine("MAIN_PAGE -> 已处于主界面")
            return

        check_and_recover_network(screen)
        interruptible_sleep(POLL_INTERVAL)


def click_exit_until_main_page():
    while True:
        check_execution_control()
        screen = capture_screen()
        if is_main_page(screen, restart_on_activity=True):
            return

        if match_roi("人物对话界面识别", screen):
            logger.info("[Dialogue] 检测到剧情对话，点击下一步")
            click_roi_center("剧情_下一步", screen)
            continue

        if match_roi("退出", screen):
            logger.info("[Exit] 退出 -> 退出")
            click_roi_center("退出", screen)
            continue

        check_and_recover_network(screen)
        interruptible_sleep(POLL_INTERVAL)


def handle_main_page_pre_actions():
    handled = False

    screen = capture_screen()
    if match_roi("战斗结束_好友列表_取消", screen):
        logger.info("[MainPage] 战斗结束_好友列表_取消 -> 战斗结束_好友列表_取消")
        click_roi_center("战斗结束_好友列表_取消", screen)
        wait_until_main_page(restart_on_activity=True)
        handled = True
        screen = capture_screen()

    if match_roi("查看无名决斗者卡组_取消", screen):
        logger.info("[MainPage] 查看无名决斗者卡组_取消 -> 查看无名决斗者卡组_取消")
        click_roi_center("查看无名决斗者卡组_取消", screen)
        wait_until_main_page(restart_on_activity=True)
        handled = True
        screen = capture_screen()

    if _dismiss_unexpected_close_modal(screen):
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
    abort_if_screen=None,
    abort_grace_seconds=3.5,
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
    entry_started_at = time.monotonic()
    last_activity = entry_started_at
    auto_duel_button_clicked = False
    set_state_machine("ENTRY -> 扫描决斗入口")

    while True:
        check_execution_control()
        screen = capture_screen()
        handled = False
        handled_click_name = None

        if (
            repeat_auto_duel_click_until_hidden
            and auto_duel_button_clicked
            and not match_roi("自动决斗", screen)
        ):
            logger.info("[Entry] 自动决斗按钮已消失，继续后续流程")
            set_state_machine("ENTRY_AUTO_STARTED -> 决斗中")
            return ENTRY_AUTO_STARTED

        if (
            auto_duel_negative_is_exit
            and ENABLE_AUTO_DUEL_NEGATIVE_CHECK
            and match_roi("自动决斗_负样本", screen)
        ):
            logger.info("[Entry] 命中：自动决斗_负样本")
            set_state_machine("ENTRY_AUTO_DUEL_NEGATIVE -> 切换手动决斗")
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
                click_roi_center(click_name, screen)

            if handled_result is not None:
                if (
                    repeat_auto_duel_click_until_hidden
                    and detect_name == "自动决斗"
                ):
                    auto_duel_button_clicked = True
                    break
                if handled_result == ENTRY_AUTO_STARTED:
                    set_state_machine("ENTRY_AUTO_STARTED -> 决斗中")
                elif handled_result == ENTRY_MANUAL_DUEL_STARTED:
                    set_state_machine("ENTRY_MANUAL_DUEL_STARTED -> 手动决斗中")
                elif handled_result == ENTRY_NO_RESOURCE:
                    set_state_machine("ENTRY_NO_RESOURCE -> 资源不足")
                return handled_result

            # 一轮只处理一个状态；处理后重新截图再判断。
            break

        if handled:
            # click_roi_center 本身已经等待 POLL_INTERVAL；
            # 只有“只识别不点击”的状态需要在这里额外等待。
            if handled_click_name is None:
                check_and_recover_network(screen)
                interruptible_sleep(POLL_INTERVAL)
            continue

        for detect_name, click_name in extra_pre_actions:
            if not match_roi(detect_name, screen):
                continue

            logger.info("[EntryExtra] %s -> %s", detect_name, click_name)
            last_activity = time.monotonic()
            click_roi_center(click_name, screen)
            handled = True
            break

        if handled:
            continue

        if check_and_recover_network(screen):
            last_activity = time.monotonic()
            continue

        if _dismiss_unexpected_close_modal(screen):
            last_activity = time.monotonic()
            continue

        if handle_main_page_activity_legend(screen):
            last_activity = time.monotonic()
            continue

        now = time.monotonic()
        if (
            abort_if_screen is not None
            and (now - entry_started_at) >= abort_grace_seconds
            and (now - last_activity) >= abort_grace_seconds
            and abort_if_screen(screen)
        ):
            logger.info(
                "[Entry] 停留原界面已超过 %.1fs，判定当前入口无决斗并提前跳过",
                abort_grace_seconds,
            )
            set_state_machine("ENTRY_NO_DUEL -> 原界面提前跳过")
            return ENTRY_NO_DUEL

        if idle_timeout is not None:
            if time.monotonic() - last_activity >= idle_timeout:
                logger.info("[Entry] 指定时间内未发现进入决斗状态")
                set_state_machine("ENTRY_NO_DUEL -> 未命中决斗")
                return ENTRY_NO_DUEL

        interruptible_sleep(POLL_INTERVAL)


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
    ("战斗结束_好友列表_取消", "战斗结束_好友列表_取消"),
    ("查看无名决斗者卡组_取消", "查看无名决斗者卡组_取消"),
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
        if detect_name == "stage4结束标志":
            matched = is_stage4_orb_limit_reached(screen)
        elif detect_name == "STAGE4_ARENA_HUB":
            matched = _is_stage4_arena_hub_page(screen)
        else:
            matched = match_roi(detect_name, screen)
        if matched:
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

    # “决斗/超速决斗”仅在手动阶段也可能代表已回到传送门决斗界面。
    if match_roi("决斗", screen):
        return POST_PORTAL_PAGE

    if match_roi("超速决斗", screen):
        return POST_PORTAL_PAGE

    # 传送门最后一场决斗耗尽道具后，返回传送门会显示“物品数量不足”而非“决斗”。
    if match_roi("人物对话界面_物品数量不足", screen):
        return POST_PORTAL_PAGE

    if is_main_page(screen, restart_on_activity=True):
        return POST_MAIN_PAGE

    return None


def _post_duel_click_with_screen(
    click_name,
    screen=None,
    extra_terminals=(),
    include_default_terminals=True,
    terminal_blockers=(),
):
    click_roi_center(click_name, screen)

    next_screen = capture_screen()
    _record_post_duel_max_level_if_visible(next_screen)
    if any(match_roi(detect_name, next_screen) for detect_name, _ in terminal_blockers):
        return None, next_screen

    terminal = detect_post_duel_terminal(
        next_screen,
        extra_terminals,
        include_default_terminals,
    )
    if terminal:
        return terminal, next_screen

    return None, next_screen


def post_duel_click(
    click_name,
    extra_terminals=(),
    include_default_terminals=True,
    terminal_blockers=(),
    screen=None,
):
    """
    结算阶段专用点击：
      1. 点击匹配到的 ROI 对应按钮；
      2. 等页面变化；
      3. 若此时已经到主页面/传送门决斗页，直接返回终点。
    """
    terminal, _ = _post_duel_click_with_screen(
        click_name,
        screen=screen,
        extra_terminals=extra_terminals,
        include_default_terminals=include_default_terminals,
        terminal_blockers=terminal_blockers,
    )
    return terminal


def _is_transition_loading_screen(screen) -> bool:
    """Return True only on near-pure-black loading frames where fallback clicks are unsafe."""
    if screen is None:
        return False
    import numpy as np

    arr = np.asarray(screen.convert("RGB"))
    if float(arr.mean()) >= 4.0:
        return False
    non_black_ratio = float((arr.max(axis=2) > 30).mean())
    return non_black_ratio < 0.02


def wait_and_finish_duel(
    extra_terminals=(),
    victory_already_visible=False,
    include_default_terminals=True,
    extra_actions=(),
    unknown_fallback_roi=None,
):
    """
    三个 Stage 共用的完整决斗结算处理器。

    1. 自动决斗已经点击以后，首次等待 DUEL_VICTORY_INITIAL_WAIT 秒，之后每 DUEL_VICTORY_POLL_INTERVAL 秒检测一次“决斗胜利_好”。
    2. 检测到以后进入统一结算循环。
    3. 每一轮只处理一个匹配界面，点击后复用返回截图继续判断，减少冗余截图。
    4. 如果连续多轮完全没有识别到已知界面，补点一次上五分之一正中间，
       用于升级/物品/动画等无 ROI 页面。
    5. 直到回到标准主页面，或者回到传送门“决斗”界面。
    """

    logger.info("[Duel] 等待战斗结束")
    set_state_machine("DUEL -> 等待战斗结束")

    victory_screen = None
    if not victory_already_visible:
        first_wait = True
        while True:
            interruptible_sleep(
                DUEL_VICTORY_INITIAL_WAIT if first_wait else DUEL_VICTORY_POLL_INTERVAL
            )
            first_wait = False

            screen = capture_screen()
            if match_roi("决斗胜利_好", screen):
                victory_screen = screen
                break

            check_and_recover_network(screen)

    logger.info("[Duel] 胜利，进入统一结算处理")
    set_state_machine("POST_DUEL -> 结算处理中")
    reset_last_duel_max_level()

    # 先处理第一次明确的“决斗胜利_好”。
    terminal, pending_screen = _post_duel_click_with_screen(
        "决斗胜利_好",
        screen=victory_screen,
        extra_terminals=extra_terminals,
        include_default_terminals=include_default_terminals,
        terminal_blockers=extra_actions,
    )
    if terminal:
        logger.info("[Duel] 结算结束：%s", terminal)
        set_state_machine(f"POST_DUEL -> {terminal}")
        return terminal

    unknown_click_misses = 0
    transition_skips = 0

    while True:
        check_execution_control()
        if pending_screen is not None:
            screen = pending_screen
            pending_screen = None
        else:
            screen = capture_screen()
            _record_post_duel_max_level_if_visible(screen)

        handled = False

        for detect_name, click_name in extra_actions:
            if match_roi(detect_name, screen):
                logger.info("[PostDuel] %s -> %s", detect_name, click_name)
                _, pending_screen = _post_duel_click_with_screen(
                    click_name,
                    screen=screen,
                    extra_terminals=extra_terminals,
                    include_default_terminals=include_default_terminals,
                    terminal_blockers=extra_actions,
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
            set_state_machine(f"POST_DUEL -> {terminal}")
            return terminal

        # 一轮截图最多执行一个明确动作；点击后复用后续截图。
        for detect_name, click_name in POST_DUEL_ACTIONS:
            if match_roi(detect_name, screen):
                logger.info("[PostDuel] %s -> %s", detect_name, click_name)
                terminal, pending_screen = _post_duel_click_with_screen(
                    click_name,
                    screen=screen,
                    extra_terminals=extra_terminals,
                    include_default_terminals=include_default_terminals,
                    terminal_blockers=extra_actions,
                )
                if terminal:
                    logger.info("[Duel] 结算结束：%s", terminal)
                    set_state_machine(f"POST_DUEL -> {terminal}")
                    return terminal

                unknown_click_misses = 0
                handled = True
                break

        if handled:
            continue

        # 未识别到任何已知结算界面：
        # 用通用点击推进升级、掉落物品、经验动画等没有专门 ROI 的页面。
        if check_and_recover_network(screen):
            unknown_click_misses = 0
            continue

        if _dismiss_unexpected_close_modal(screen):
            unknown_click_misses = 0
            continue

        if handle_main_page_activity_legend(screen):
            unknown_click_misses = 0
            continue

        if _is_transition_loading_screen(screen) and transition_skips < 5:
            transition_skips += 1
            interruptible_sleep(POST_DUEL_UNKNOWN_CLICK_INTERVAL)
            continue

        transition_skips = 0

        unknown_click_misses += 1
        logger.info(
            "[PostDuel] 未命中已知结算模板：%s/%s",
            unknown_click_misses,
            TOP_QUARTER_FALLBACK_MISSES,
        )
        if unknown_click_misses >= TOP_QUARTER_FALLBACK_MISSES:
            if unknown_fallback_roi and match_roi(unknown_fallback_roi, screen):
                logger.info(
                    "[PostDuel] 连续未命中已知结算模板，点击兜底按钮：%s",
                    unknown_fallback_roi,
                )
                click_roi_center(unknown_fallback_roi, screen)
                unknown_click_misses = 0
                continue
            logger.info("[PostDuel] 连续未命中已知结算模板，执行通用推进点击")
            click_screen_top_fifth(screen)
            unknown_click_misses = 0
            continue

        interruptible_sleep(POST_DUEL_UNKNOWN_CLICK_INTERVAL)


# ============================================================
# Stage 公共入口
# ============================================================


START_STAGE_POPUP_ACTIONS = (
    ("出现信息", "出现信息_关闭"),
    ("广告", "广告"),
    ("退出", "退出"),
)


def start_stage(number, max_wait_seconds=45.0):
    global network_recoveries

    check_execution_control()
    network_recoveries = 0
    update_runtime_state(
        stage_id=number,
        stage_label=format_stage_label(number),
        network_recoveries=0,
        state_machine=f"STAGE{number}_INIT -> 检查主界面",
    )
    logger.info("[Stage%s] 开始 (%s)", number, format_stage_label(number))

    deadline = time.monotonic() + max_wait_seconds
    last_center_tap = 0.0

    while True:
        check_execution_control()
        screen = capture_screen()

        if is_main_page(screen, restart_on_activity=True):
            return True

        if match_roi("登录界面", screen):
            logger.info("[Stage%s] 启动时检测到登录界面，点击开始游戏", number)
            click_roi_center("登录界面", screen)
            deadline = time.monotonic() + max_wait_seconds
            last_center_tap = time.monotonic()
            interruptible_sleep(5.0)
            continue

        handled = False
        for detect_name, click_name in START_STAGE_POPUP_ACTIONS:
            if match_roi(detect_name, screen):
                logger.info("[Stage%s] 启动时检测到%s，点击处理", number, detect_name)
                click_roi_center(click_name, screen)
                handled = True
                break
        if handled:
            continue

        if check_and_recover_network(screen):
            continue

        if _dismiss_unexpected_close_modal(screen):
            continue

        now = time.monotonic()
        if now >= deadline:
            break

        if (now - last_center_tap) >= 3.0:
            x = screen.width // 2
            y = screen.height // 2
            logger.info("[Stage%s] 启动时点击屏幕中心 (%s, %s)", number, x, y)
            run_adb("shell", "input", "tap", str(x), str(y))
            last_center_tap = now

        interruptible_sleep(POLL_INTERVAL)

    final_screen = capture_screen()
    check_and_recover_network(final_screen)
    if is_main_page(final_screen, restart_on_activity=True):
        return True
    logger.warning("请回到主界面")
    return False


def run_stage_until_no_restart(number, stage_func):
    while True:
        try:
            stage_func()
            break
        except RestartCurrentStage as error:
            logger.info("[Stage%s] %s", number, error)

    if ENABLE_POST_STAGE_MISSION_COLLECT and number in ALL_STAGE_IDS:
        logger.info("[Stage%s] 阶段结束，开始检查四个任务栏目并一键收取已完成任务", number)
        set_state_machine(f"STAGE{number} -> 检查并收取任务")
        try:
            collect_completed_missions()
        except (StopRequested, KeyboardInterrupt):
            raise
        except Exception as error:
            logger.warning("[Mission] Stage%s 结束后自动收取任务异常（已跳过，不影响后续流程）：%s", number, error)


def _swipe_base_points(
    screen,
    base_x1: float,
    base_y1: float,
    base_x2: float,
    base_y2: float,
    duration_ms: int = 400,
    label: str = "",
    log_prefix: str = "CharSwitch",
):
    x1 = int(screen.width * (base_x1 / 720.0))
    y1 = int(screen.height * (base_y1 / 1280.0))
    x2 = int(screen.width * (base_x2 / 720.0))
    y2 = int(screen.height * (base_y2 / 1280.0))
    if label:
        logger.info("[%s] 滑动 (%s, %s) -> (%s, %s) [%s]", log_prefix, x1, y1, x2, y2, label)
    run_adb(
        "shell",
        "input",
        "swipe",
        str(x1),
        str(y1),
        str(x2),
        str(y2),
        str(int(duration_ms)),
    )


def _crop_base_box(screen, x1: float, y1: float, x2: float, y2: float):
    import numpy as np

    rgb = screen.convert("RGB")
    w, h = rgb.size
    left = max(0, min(w - 1, int(round(x1 * w / 720.0))))
    top = max(0, min(h - 1, int(round(y1 * h / 1280.0))))
    right = max(left + 1, min(w, int(round(x2 * w / 720.0))))
    bottom = max(top + 1, min(h, int(round(y2 * h / 1280.0))))
    return np.asarray(rgb)[top:bottom, left:right]


def _ocr_crop_lines(image_or_array, upscale: int = 2) -> list[tuple[str, float, float]]:
    """Run offline Windows OCR (zh-Hans-CN) on a cropped PIL image or RGB ndarray."""
    import json
    import tempfile
    from PIL import Image

    if os.name != "nt":
        return []

    if isinstance(image_or_array, Image.Image):
        crop_img = image_or_array.convert("RGB")
    else:
        crop_img = Image.fromarray(image_or_array.astype("uint8"), mode="RGB")

    did_upscale = bool(upscale > 1 and max(crop_img.size) < 900)
    if did_upscale:
        crop_img = crop_img.resize(
            (crop_img.width * upscale, crop_img.height * upscale),
            Image.Resampling.LANCZOS,
        )

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp_path = tmp.name
        crop_img.save(tmp_path)

        ps_path = tmp_path.replace("'", "''")
        ps_script = f"""
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[void][Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]
[void][Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
[void][Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType=WindowsRuntime]
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {{ $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' }})[0]
function Await($WinRtTask, $ResultType) {{
    $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.Wait() | Out-Null
    $netTask.Result
}}
$lang = [Windows.Globalization.Language]::new('zh-Hans-CN')
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
if ($null -eq $engine) {{ Write-Output '[]'; exit 0 }}
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync('{ps_path}')) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
try {{
    $dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $res = Await ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
    $items = New-Object System.Collections.ArrayList
    foreach ($line in $res.Lines) {{
        $firstWord = @($line.Words)[0]
        if ($null -eq $firstWord) {{ continue }}
        $r = $firstWord.BoundingRect
        [void]$items.Add([pscustomobject]@{{ t = [string]$line.Text; x = [double]$r.X; y = [double]$r.Y }})
    }}
    if ($items.Count -eq 0) {{ Write-Output '[]' }} else {{ Write-Output (ConvertTo-Json -InputObject @($items) -Compress) }}
}} finally {{
    $stream.Dispose()
}}
"""
        import base64

        encoded = base64.b64encode(ps_script.encode("utf-16-le")).decode("ascii")
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-OutputFormat",
                "Text",
                "-EncodedCommand",
                encoded,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            **_subprocess_kwargs(),
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            logger.debug("[OCR] PowerShell exit=%s stderr=%s", proc.returncode, (proc.stderr or "").strip())
            return []
        payload = json.loads(proc.stdout.strip())
        if isinstance(payload, dict):
            payload = [payload]
        scale = float(upscale) if did_upscale else 1.0
        return [
            (str(item.get("t", "")), float(item.get("x", 0.0)) / scale, float(item.get("y", 0.0)) / scale)
            for item in payload
            if isinstance(item, dict)
        ]
    except Exception as error:
        logger.debug("[OCR] 识别失败：%s", error)
        return []
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _ocr_compact_text(image_or_array, upscale: int = 2) -> str:
    return "".join(t.replace(" ", "") for t, _, _ in _ocr_crop_lines(image_or_array, upscale=upscale))


def reset_last_duel_max_level() -> None:
    global _last_duel_character_maxed
    with _LAST_DUEL_MAX_LOCK:
        _last_duel_character_maxed = False


def consume_last_duel_max_level() -> bool:
    global _last_duel_character_maxed
    with _LAST_DUEL_MAX_LOCK:
        val = bool(_last_duel_character_maxed)
        _last_duel_character_maxed = False
        return val


def is_post_duel_character_max_level(screen=None) -> bool:
    """
    Detect whether the post-duel settlement 角色等级 screen shows max level
    ('最多' in gold + full orange-red or sky-blue EXP bar + 角色等级 label).
    Coordinates measured on 720x1280 live Duel Links captures (scalable to any 9:16 resolution).
    """
    if screen is None:
        screen = capture_screen()

    lbl = _crop_base_box(screen, 240, 565, 440, 615)
    bar = _crop_base_box(screen, 60, 635, 625, 670)
    zd = _crop_base_box(screen, 550, 480, 660, 535)

    gold_zd = (
        (zd[:, :, 0] > 200)
        & (zd[:, :, 1] > 160)
        & (zd[:, :, 2] < 80)
    ).mean()
    if gold_zd < 0.04:
        return False

    orange_lbl = (
        (lbl[:, :, 0] > 200)
        & (lbl[:, :, 1] >= 65)
        & (lbl[:, :, 1] <= 145)
        & (lbl[:, :, 2] < 80)
    ).mean()
    orange_bar = (
        (bar[:, :, 0] > 210)
        & (bar[:, :, 1] >= 75)
        & (bar[:, :, 1] <= 145)
        & (bar[:, :, 2] < 80)
    ).mean()
    if orange_lbl >= 0.08 and orange_bar >= 0.55:
        return True

    blue_lbl = (
        (lbl[:, :, 2] > 150)
        & (lbl[:, :, 2] > lbl[:, :, 0])
    ).mean()
    blue_bar = (
        (bar[:, :, 2] > 170)
        & ((bar[:, :, 2].astype("int16") - bar[:, :, 0].astype("int16")) >= 70)
    ).mean()
    if blue_lbl >= 0.10 and blue_bar >= 0.55:
        return True

    yellow_bar = (
        (bar[:, :, 0] > 200)
        & (bar[:, :, 1] > 150)
        & (bar[:, :, 2] < 85)
    ).mean()
    if yellow_bar >= 0.55 and (
        orange_lbl >= 0.08 or blue_lbl >= 0.10 or "最多" in _ocr_compact_text(zd, upscale=3)
    ):
        return True
    return False


def _record_post_duel_max_level_if_visible(screen) -> bool:
    global _last_duel_character_maxed
    if screen is None:
        return False
    if is_post_duel_character_max_level(screen):
        with _LAST_DUEL_MAX_LOCK:
            if not _last_duel_character_maxed:
                logger.info("[PostDuel] 检测到当前结算角色已满级（最多）")
            _last_duel_character_maxed = True
        return True
    return False


def is_character_screen_max_level(screen=None) -> bool:
    """
    Detect max level on the Character Screen via gold '最多' badge (or legacy yellow full EXP bar) and absent blue '+'.
    """
    if screen is None:
        screen = capture_screen()

    bar = _crop_base_box(screen, 460, 995, 718, 1018)
    plus = _crop_base_box(screen, 680, 945, 718, 985)
    yellow_bar = (
        (bar[:, :, 0] > 200)
        & (bar[:, :, 1] > 160)
        & (bar[:, :, 2] < 80)
    ).mean()
    blue_plus = (
        (plus[:, :, 2] > 160)
        & (plus[:, :, 1] > 90)
        & (plus[:, :, 0] < 100)
    ).mean()
    if blue_plus >= 0.04:
        return False
    if yellow_bar >= 0.45:
        return True

    zd = _crop_base_box(screen, 620, 975, 718, 1025)
    zd_narrow = _crop_base_box(screen, 635, 982, 715, 1018)
    gold_zd = (
        (zd[:, :, 0] > 200)
        & (zd[:, :, 1] > 160)
        & (zd[:, :, 2] < 80)
    ).mean()
    narrow_gold_zd = (
        (zd_narrow[:, :, 0] > 200)
        & (zd_narrow[:, :, 1] > 160)
        & (zd_narrow[:, :, 2] < 80)
    ).mean()
    if narrow_gold_zd >= 0.08:
        return True
    if gold_zd >= 0.035 and "最多" in _ocr_compact_text(zd, upscale=3):
        return True
    return False


def _has_bottom_back_button(screen) -> bool:
    back = _crop_base_box(screen, 15, 1195, 105, 1260)
    blue_bg = ((back[:, :, 2] > 120) & (back[:, :, 0] < 60)).mean()
    white_arrow = ((back[:, :, 0] > 200) & (back[:, :, 1] > 200) & (back[:, :, 2] > 200)).mean()
    return bool(blue_bg >= 0.25 and white_arrow >= 0.04)


def _is_world_picker_open(screen) -> bool:
    if is_main_page(screen) or not _has_bottom_back_button(screen):
        return False
    # In World Picker, bottom footer (y=1160..1245) and upper picker frame (y=645..710) are dark uniform grid.
    bottom = _crop_base_box(screen, 180, 1160, 680, 1245)
    mid_top = _crop_base_box(screen, 60, 645, 660, 710)
    return bool(bottom.std() < 45.0 and mid_top.std() < 32.0)


def _is_character_screen(screen) -> bool:
    if is_main_page(screen) or not _has_bottom_back_button(screen):
        return False
    if _is_world_picker_open(screen):
        return False
    # Top bar has 更换系列 button at (90..235, 45..90) and portrait carousel at bottom (180..680, 1160..1245).
    top_pill = _crop_base_box(screen, 90, 45, 235, 90)
    bottom_bar = _crop_base_box(screen, 180, 1160, 680, 1245)
    pill_blue = ((top_pill[:, :, 2] > 110) & (top_pill[:, :, 0] < 50)).mean()
    if pill_blue < 0.08 or bottom_bar.std() < 45.0:
        return False
    return not _is_deck_editor_screen(screen)


def _is_deck_editor_screen(screen) -> bool:
    if not _has_bottom_back_button(screen):
        return False
    header = _ocr_compact_text(_crop_base_box(screen, 0, 0, 720, 300), upscale=1)
    if ("卡组编辑" in header or "卡組編輯" in header) and "来源卡组" not in header and "目标卡组" not in header:
        return True
    return False


def _open_character_screen_from_main(max_wait_seconds: float = 12.0) -> bool:
    wait_until_main_page(restart_on_activity=True)
    handle_main_page_pre_actions()
    screen = capture_screen()
    _tap_base_point(screen, 635, 1135, "打开角色界面", log_prefix="CharSwitch")
    deadline = time.monotonic() + max_wait_seconds
    while time.monotonic() < deadline:
        check_execution_control()
        interruptible_sleep(0.6)
        cur = capture_screen()
        if _is_character_screen(cur):
            return True
    return False


def _return_to_main_page_cleanly(max_steps: int = 8) -> bool:
    for _ in range(max_steps):
        check_execution_control()
        screen = capture_screen()
        if _is_missions_modal_open(screen):
            _tap_base_point(screen, 360, 1155, "关闭任务面板", log_prefix="Mission")
            interruptible_sleep(1.5)
            continue
        if is_main_page(screen, restart_on_activity=True):
            return True
        if match_roi("人物对话界面识别", screen):
            logger.info("[Dialogue] 检测到剧情对话，点击下一步")
            click_roi_center("剧情_下一步", screen)
            continue

        if match_roi("退出", screen):
            click_roi_center("退出", screen, wait_seconds=1.5)
            continue
        if _dismiss_unexpected_close_modal(screen):
            interruptible_sleep(1.0)
            continue
        # Close modal dialogs ('关闭' / '取消') if open, otherwise tap bottom Home or Back.
        dialog_txt = _ocr_compact_text(_crop_base_box(screen, 120, 620, 600, 760), upscale=1)
        if "取消" in dialog_txt:
            _tap_base_point(screen, 205, 705, "关闭弹窗(取消)", log_prefix="CharSwitch")
            interruptible_sleep(1.0)
            continue
        if _is_deck_editor_screen(screen):
            _tap_base_point(screen, 660, 1236, "返回主页(Home)", log_prefix="CharSwitch")
            interruptible_sleep(2.0)
            continue
        if _has_bottom_back_button(screen):
            _tap_base_point(screen, 60, 1225, "点击返回上一级", log_prefix="CharSwitch")
            interruptible_sleep(1.8)
            continue
        check_and_recover_network(screen)
        interruptible_sleep(1.0)
    return is_main_page(restart_on_activity=True)


MISSION_TABS: tuple[tuple[str, int, int], ...] = (
    ("活动", 125, 140),
    ("世界", 282, 140),
    ("每周", 438, 140),
    ("生涯", 595, 140),
)


def _is_missions_modal_open(screen=None) -> bool:
    """Detect whether the 4-tab 任务 (Missions) overlay modal is open."""
    if screen is None:
        screen = capture_screen()

    close_box = _crop_base_box(screen, 180, 1105, 540, 1205)
    blue_diff = close_box[:, :, 2].astype("int16") - close_box[:, :, 0].astype("int16")
    blue_ratio = ((blue_diff >= 55) & (close_box[:, :, 2] >= 110)).mean()
    if blue_ratio < 0.25:
        return False

    tabs_ocr = _ocr_compact_text(_crop_base_box(screen, 60, 110, 660, 175), upscale=2)
    tab_hits = sum(1 for tab_name, _, _ in MISSION_TABS if tab_name in tabs_ocr)
    return tab_hits >= 2


def _find_missions_collect_all_button(screen) -> tuple[int, int] | None:
    """
    Locate the green '收取所有' banner button under the Missions tabs if completed missions exist.
    Returns (x, y) in 720x1280 base coordinates, or None when absent.
    """
    import numpy as np

    arr = np.asarray(_crop_base_box(screen, 70, 180, 650, 325))
    is_green = (
        (arr[:, :, 1].astype("int16") - arr[:, :, 0].astype("int16") >= 25)
        & (arr[:, :, 1].astype("int16") - arr[:, :, 2].astype("int16") >= 25)
        & (arr[:, :, 1] >= 75)
    )
    active_rows = np.where(is_green.mean(axis=1) >= 0.45)[0]
    if len(active_rows) < 20:
        return None

    y1 = 180 + int(active_rows.min())
    y2 = 180 + int(active_rows.max())
    cy = (y1 + y2) // 2
    btn_txt = _ocr_compact_text(
        _crop_base_box(screen, 220, max(175, cy - 28), 500, min(335, cy + 28)),
        upscale=2,
    )
    if any(kw in btn_txt for kw in ("收取", "所有", "全部")):
        return (360, cy)
    return None


def _open_missions_modal_from_main(max_attempts: int = 3) -> bool:
    for attempt in range(max_attempts):
        check_execution_control()
        cur = capture_screen()
        if _is_missions_modal_open(cur):
            return True
        if not is_main_page(cur, restart_on_activity=False):
            if not _return_to_main_page_cleanly():
                return False
            cur = capture_screen()
        else:
            handle_main_page_pre_actions()
            cur = capture_screen()
            if _is_missions_modal_open(cur):
                return True

        _tap_base_point(cur, 238, 1136, f"打开任务面板 ({attempt + 1}/{max_attempts})", log_prefix="Mission")
        for _ in range(8):
            check_execution_control()
            interruptible_sleep(0.6)
            after = capture_screen()
            if _is_missions_modal_open(after):
                return True
    return False


def _close_missions_modal(max_steps: int = 6) -> bool:
    for _ in range(max_steps):
        check_execution_control()
        screen = capture_screen()
        if _dismiss_unexpected_close_modal(screen):
            interruptible_sleep(1.0)
            continue
        if _is_missions_modal_open(screen):
            _tap_base_point(screen, 360, 1155, "关闭任务面板", log_prefix="Mission")
            interruptible_sleep(1.5)
            continue
        return True
    return not _is_missions_modal_open(capture_screen())


def collect_completed_missions() -> int:
    """
    Open the bottom '任务' modal from Main Page, visit all 4 tabs (活动/世界/每周/生涯),
    click green '收取所有' whenever available, dismiss reward dialogs, and return to Main Page.
    """
    logger.info("[Mission] 准备进入任务面板检查四个栏目")
    if not _open_missions_modal_from_main():
        logger.warning("[Mission] 未能打开任务面板，跳过本次任务收取")
        _return_to_main_page_cleanly()
        return 0

    collected_batches = 0
    try:
        for tab_name, tx, ty in MISSION_TABS:
            check_execution_control()
            cur = capture_screen()
            if not _is_missions_modal_open(cur):
                if not _open_missions_modal_from_main():
                    logger.warning("[Mission] 检查栏目[%s]前任务面板已关闭且无法重开，中止", tab_name)
                    break
                cur = capture_screen()

            _tap_base_point(cur, tx, ty, f"切换任务栏目[{tab_name}]", log_prefix="Mission")
            interruptible_sleep(1.0)

            for _ in range(3):
                check_execution_control()
                screen = capture_screen()
                if not _is_missions_modal_open(screen):
                    if _dismiss_unexpected_close_modal(screen):
                        interruptible_sleep(1.2)
                        continue
                    if not _open_missions_modal_from_main():
                        break
                    cur = capture_screen()
                    _tap_base_point(cur, tx, ty, f"重新选择任务栏目[{tab_name}]", log_prefix="Mission")
                    interruptible_sleep(1.0)
                    screen = capture_screen()

                btn = _find_missions_collect_all_button(screen)
                if btn is None:
                    logger.info("[Mission] 栏目[%s]暂无已完成可收取任务", tab_name)
                    break

                _tap_base_point(screen, btn[0], btn[1], f"一键收取任务[{tab_name}]", log_prefix="Mission")
                collected_batches += 1

                # Dismiss reward / stage-up popups until Missions modal is back or settled.
                for _ in range(8):
                    check_execution_control()
                    interruptible_sleep(1.2)
                    after = capture_screen()
                    if _is_missions_modal_open(after):
                        break
                    if _dismiss_unexpected_close_modal(after):
                        continue
                    if check_and_recover_network(after):
                        continue
                    if match_roi("剧情_下一步", after):
                        click_roi_center("剧情_下一步", after)
                        continue
                    if not is_main_page(after, restart_on_activity=False):
                        click_screen_top_fifth(after)
    finally:
        _close_missions_modal()

    logger.info("[Mission] 四个任务栏目检查完毕，本次共一键收取 %s 批", collected_batches)
    return collected_batches


def _get_character_banner_patch(screen):
    import cv2

    patch = _crop_base_box(screen, 15, 130, 400, 270)
    return cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY)


def _match_patch_corr(patch_a, patch_b) -> float:
    import cv2

    if patch_a is None or patch_b is None or patch_a.shape != patch_b.shape:
        return 0.0
    score = cv2.matchTemplate(patch_a, patch_b, cv2.TM_CCOEFF_NORMED)
    return float(score[0, 0])


def _is_seen_patch(patch, seen_patches: list, threshold: float = 0.92) -> bool:
    return any(_match_patch_corr(patch, prev) >= threshold for prev in seen_patches)


def _read_character_name_text(screen) -> str:
    # Check both banner strip and top-300 context at native scale for reliable stylized Chinese reading.
    txt = _ocr_compact_text(_crop_base_box(screen, 15, 125, 470, 240), upscale=1)
    if not txt:
        lines = _ocr_crop_lines(_crop_base_box(screen, 0, 120, 520, 320), upscale=1)
        for t, _, y in lines:
            if y < 120:
                txt = t.replace(" ", "")
                break
    return txt or "未知角色"


def _read_character_active_deck_name(screen) -> str:
    # Native-scale top-300px header consistently captures '融合挂机' on Character Screen.
    lines = _ocr_crop_lines(_crop_base_box(screen, 0, 0, 720, 300), upscale=1)
    for t, x, y in lines:
        if x >= 340 and y <= 95:
            return t.replace(" ", "")
    return ""


def _find_deck_editor_rows(screen, y_max: int = 1135):
    import numpy as np

    rgb = screen.convert("RGB")
    arr = np.asarray(rgb)
    scale_x = rgb.width / 720.0
    scale_y = rgb.height / 1280.0
    if rgb.size != (720, 1280):
        arr = np.asarray(rgb.resize((720, 1280)))

    candidates = []
    for y in range(230, min(1135, y_max)):
        line = arr[y, 180:650]
        if ((line[:, 0] < 110) & (line[:, 1] > 165) & (line[:, 2] > 175)).mean() > 0.55:
            candidates.append(y)

    clusters = []
    for y in candidates:
        if not clusters or y - clusters[-1][-1] > 8:
            clusters.append([y])
        else:
            clusters[-1].append(y)

    rows = []
    for cl in clusters:
        y = cl[0]
        if y + 148 > y_max + 20:
            continue
        portrait_std = float(arr[y + 35 : y + 95, 25:110].std())
        has_bottom = any(abs(c[0] - (y + 152)) <= 10 for c in clusters)
        if has_bottom and portrait_std > 25.0:
            rows.append(
                {
                    "y_top": y,
                    "portrait": arr[y + 24 : y + 124, 24:128].copy(),
                    "slots": _classify_row_slots(arr, y),
                    "scale_x": scale_x,
                    "scale_y": scale_y,
                }
            )
    return rows


def _classify_row_slots(arr_720, ry: int) -> list[dict]:
    import numpy as np

    slots = []
    for idx, xc in enumerate((242, 378, 514, 650)):
        card = arr_720[ry + 12 : ry + 104, xc - 34 : xc + 34]
        tri = arr_720[ry + 4 : ry + 38, xc + 10 : xc + 45]
        dbox = arr_720[ry + 65 : ry + 105, xc - 52 : xc - 15]

        red_tri = float(((tri[:, :, 0] > 175) & (tri[:, :, 1] < 65) & (tri[:, :, 2] < 65)).mean())
        brown = float(((card[:, :, 0] > card[:, :, 2] + 8) & (card[:, :, 0] < 115) & (card[:, :, 1] < 85)).mean())
        cyan_box = float(((dbox[:, :, 2] > 170) & (dbox[:, :, 1] > 140) & (dbox[:, :, 0] < 70)).mean())

        if red_tri >= 0.15 and brown >= 0.35 and cyan_box >= 0.02:
            kind = "empty_candidate"
        elif cyan_box >= 0.02:
            kind = "configured_candidate"
        else:
            kind = "none"

        slots.append(
            {
                "index": idx,
                "xc": xc,
                "yc": ry + 70,
                "kind": kind,
                "red_tri": red_tri,
                "brown": brown,
                "cyan_box": cyan_box,
            }
        )
    return slots


def _inspect_slot_label(arr_720, ry: int, xc: int) -> str:
    crop = arr_720[ry + 114 : min(1280, ry + 152), max(160, xc - 62) : min(715, xc + 62)]
    return _ocr_compact_text(crop, upscale=2)


def _is_fusion_deck_name(name: str, preferred_deck: str = PREFERRED_FARM_DECK_NAME) -> bool:
    if not name:
        return False
    cleaned = name.replace(" ", "")
    if preferred_deck in cleaned:
        return True
    return "融合" in cleaned and "挂机" in cleaned


def _row_find_fusion_slot(screen, row: dict, preferred_deck: str = PREFERRED_FARM_DECK_NAME):
    import numpy as np

    arr_720 = np.asarray(screen.convert("RGB").resize((720, 1280)))
    ry = row["y_top"]
    for slot in row["slots"]:
        if slot["kind"] != "configured_candidate":
            continue
        label = _inspect_slot_label(arr_720, ry, slot["xc"])
        if _is_fusion_deck_name(label, preferred_deck):
            return slot
    return None


def _row_find_empty_slot(screen, row: dict):
    import numpy as np

    arr_720 = np.asarray(screen.convert("RGB").resize((720, 1280)))
    ry = row["y_top"]
    for slot in row["slots"]:
        if slot["kind"] != "empty_candidate":
            continue
        label = _inspect_slot_label(arr_720, ry, slot["xc"])
        # Empty slot label is always '卡组' (with red ! + brown card-back verified above).
        if not label or "卡组" in label or "卡組" in label:
            return slot
    return None


def _find_matching_deck_row(rows: list[dict], target_portrait_rgb):
    import cv2

    best_row = None
    best_score = 0.0
    t_gray = cv2.cvtColor(target_portrait_rgb, cv2.COLOR_RGB2GRAY)
    for row in rows:
        r_gray = cv2.cvtColor(row["portrait"], cv2.COLOR_RGB2GRAY)
        if r_gray.shape != t_gray.shape:
            continue
        score = float(cv2.matchTemplate(r_gray, t_gray, cv2.TM_CCOEFF_NORMED)[0, 0])
        if score > best_score:
            best_score = score
            best_row = row
    if best_row is not None and best_score >= 0.78:
        return best_row
    return None


def _is_preview_slot_truly_empty(screen) -> bool:
    """
    Safety lock: on the target-slot preview screen, verify slot 1 has no card art
    AND the red warning banner ('主卡组必须包含20张到30张卡') is present before tapping 好.
    """
    slot1_card = _crop_base_box(screen, 22, 235, 118, 385)
    if float(slot1_card.std()) >= 30.0:
        return False
    warn_txt = _ocr_compact_text(_crop_base_box(screen, 35, 160, 540, 222), upscale=2)
    return bool("20张到30张" in warn_txt or "必须包含20" in warn_txt or "主卡组必须" in warn_txt)


def _scroll_deck_editor_to_top(screen_ref=None, max_swipes: int = 16):
    import numpy as np

    cur = screen_ref or capture_screen()
    prev_body = np.asarray(cur.convert("RGB").resize((720, 1280)))[250:1080, 15:700]
    for _ in range(max_swipes):
        check_execution_control()
        _swipe_base_points(cur, 160, 460, 160, 840, duration_ms=500, label="滚回卡组顶部", log_prefix="DeckCfg")
        interruptible_sleep(0.9)
        nxt = capture_screen()
        nxt_body = np.asarray(nxt.convert("RGB").resize((720, 1280)))[250:1080, 15:700]
        diff = float(np.abs(nxt_body.astype(int) - prev_body.astype(int)).mean())
        cur = nxt
        prev_body = nxt_body
        if diff < 2.0:
            break
    return cur


def _copy_fusion_deck_from_deck_editor(
    target_portrait_rgb,
    preferred_deck: str = PREFERRED_FARM_DECK_NAME,
    equip_character: bool = False,
) -> bool:
    """
    Starting inside 卡组编辑器 list view, copy `preferred_deck` into the first
    unconfigured ('!') slot of the row matching `target_portrait_rgb`.
    Never overwrites any non-empty slot (enforced both on row classification and preview `主卡组0` check).
    """
    import numpy as np

    screen = capture_screen()
    _tap_base_point(screen, 365, 1235, "点击复制卡组", log_prefix="DeckCfg")

    # 1. Wait for 选择来源卡组 screen with rows rendered
    source_ready = False
    for _ in range(12):
        check_execution_control()
        interruptible_sleep(0.8)
        cur = capture_screen()
        sub = _ocr_compact_text(_crop_base_box(cur, 0, 0, 720, 220), upscale=1)
        if "来源卡组" in sub and len(_find_deck_editor_rows(cur, y_max=1110)) >= 1:
            source_ready = True
            screen = cur
            break
    if not source_ready:
        logger.warning("[DeckCfg] 未能进入选择来源卡组界面")
        return False

    # 2. Find any preferred_deck ('融合挂机') slot to use as copy source (controlled slow drag, zero fling)
    source_slot = None
    prev_body = None
    checked_from_top = False
    for _ in range(36):
        check_execution_control()
        rows = _find_deck_editor_rows(screen, y_max=1110)
        for row in rows:
            found = _row_find_fusion_slot(screen, row, preferred_deck)
            if found is not None:
                source_slot = found
                break
        if source_slot is not None:
            break

        cur_body = np.asarray(screen.convert("RGB").resize((720, 1280)))[260:1100, 15:700]
        if prev_body is not None:
            diff = float(np.abs(cur_body.astype(int) - prev_body.astype(int)).mean())
            if diff < 2.0:
                if not checked_from_top:
                    checked_from_top = True
                    screen = _scroll_deck_editor_to_top(screen)
                    prev_body = None
                    continue
                break
        prev_body = cur_body
        _swipe_base_points(screen, 160, 760, 160, 460, duration_ms=550, label="向下查找来源卡组", log_prefix="DeckCfg")
        interruptible_sleep(0.9)
        screen = capture_screen()

    if source_slot is None:
        logger.warning("[DeckCfg] 未找到来源卡组：%s", preferred_deck)
        _tap_base_point(screen, 60, 1236, "退出复制来源", log_prefix="DeckCfg")
        interruptible_sleep(1.2)
        return False

    _tap_base_point(screen, source_slot["xc"], source_slot["yc"], f"选择来源_{preferred_deck}", log_prefix="DeckCfg")

    # 3. Wait for source preview ('复制' button at bottom) -> tap 复制 -> wait for 选择目标卡组
    copy_btn_ready = False
    for _ in range(10):
        check_execution_control()
        interruptible_sleep(0.8)
        cur = capture_screen()
        if not _is_deck_editor_screen(cur) and len(_find_deck_editor_rows(cur, y_max=1110)) == 0:
            # Source preview shows '复制' at bottom bar and progress stepper '复制来源' (green) on bottom left.
            stepper_left = _crop_base_box(cur, 15, 1135, 245, 1185)
            green_left = ((stepper_left[:, :, 1] > 105) & (stepper_left[:, :, 0] < 60)).mean()
            btn_txt = _ocr_compact_text(_crop_base_box(cur, 160, 1185, 560, 1275), upscale=2)
            if "复制" in btn_txt or green_left >= 0.25:
                copy_btn_ready = True
                screen = cur
                break
    if not copy_btn_ready:
        logger.warning("[DeckCfg] 未进入来源卡组预览界面")
        _tap_base_point(screen, 60, 1236, "返回卡组编辑器", log_prefix="DeckCfg")
        interruptible_sleep(1.5)
        return False

    _tap_base_point(screen, 365, 1235, "点击复制", log_prefix="DeckCfg")

    target_ready = False
    for _ in range(14):
        check_execution_control()
        interruptible_sleep(0.9)
        cur = capture_screen()
        sub = _ocr_compact_text(_crop_base_box(cur, 0, 0, 720, 220), upscale=1)
        if "目标卡组" in sub and len(_find_deck_editor_rows(cur, y_max=1110)) >= 1:
            target_ready = True
            screen = cur
            break
    if not target_ready:
        logger.warning("[DeckCfg] 未进入选择目标卡组界面")
        return False

    # 4. Scan down cleanly along x=160 (vertical gap between portrait & deck slots)
    matched_row = None
    prev_body = None
    checked_from_top = False
    for _ in range(55):
        check_execution_control()
        rows = _find_deck_editor_rows(screen, y_max=1110)
        matched_row = _find_matching_deck_row(rows, target_portrait_rgb)
        if matched_row is not None:
            break

        cur_body = np.asarray(screen.convert("RGB").resize((720, 1280)))[260:1100, 15:700]
        if prev_body is not None:
            diff = float(np.abs(cur_body.astype(int) - prev_body.astype(int)).mean())
            if diff < 2.0:
                if not checked_from_top:
                    checked_from_top = True
                    screen = _scroll_deck_editor_to_top(screen)
                    prev_body = None
                    continue
                break
        prev_body = cur_body
        _swipe_base_points(screen, 160, 760, 160, 460, duration_ms=550, label="向下查找目标角色", log_prefix="DeckCfg")
        interruptible_sleep(0.9)
        screen = capture_screen()

    if matched_row is None:
        logger.warning("[DeckCfg] 未在目标卡组列表中定位到目标角色")
        _tap_base_point(screen, 60, 1236, "返回上一级", log_prefix="DeckCfg")
        interruptible_sleep(1.5)
        return False

    empty_slot = _row_find_empty_slot(screen, matched_row)
    if empty_slot is None:
        logger.warning("[DeckCfg] 目标角色无未配置(!)卡组空位，跳过以防覆盖已有卡组")
        _tap_base_point(screen, 60, 1236, "返回上一级", log_prefix="DeckCfg")
        interruptible_sleep(1.5)
        return False

    _tap_base_point(screen, empty_slot["xc"], empty_slot["yc"], "打开目标空卡组预览", log_prefix="DeckCfg")

    # 5. Mandatory preview guard: verify empty slot before tapping 好
    preview_ready = False
    for attempt in range(10):
        check_execution_control()
        interruptible_sleep(0.8)
        cur = capture_screen()
        if len(_find_deck_editor_rows(cur, y_max=1110)) == 0:
            # Target preview highlights progress stepper '复制目标' (green) in middle (x=250..470, y=1135..1185).
            stepper_mid = _crop_base_box(cur, 250, 1135, 470, 1185)
            green_mid = ((stepper_mid[:, :, 1] > 105) & (stepper_mid[:, :, 0] < 60)).mean()
            if green_mid >= 0.25:
                preview_ready = True
                screen = cur
                break
        elif attempt == 2:
            # Re-tap once in case the previous drag momentum swallowed the first tap.
            _tap_base_point(cur, empty_slot["xc"], empty_slot["yc"], "重试打开目标空卡组预览", log_prefix="DeckCfg")

    if not preview_ready or not _is_preview_slot_truly_empty(screen):
        logger.warning("[DeckCfg] 安全校验未通过：目标槽位非空卡组，取消复制")
        _tap_base_point(screen, 60, 1236, "取消非空槽位", log_prefix="DeckCfg")
        interruptible_sleep(1.2)
        cur = capture_screen()
        if not _is_deck_editor_screen(cur):
            _tap_base_point(cur, 60, 1236, "退出复制目标", log_prefix="DeckCfg")
            interruptible_sleep(1.5)
        return False

    _tap_base_point(screen, 365, 1235, "确认目标空卡组(好)", log_prefix="DeckCfg")

    # 6. Wait for post-copy deck editor with '保存' -> click '保存' -> answer dialogs
    save_ready = False
    for _ in range(12):
        check_execution_control()
        interruptible_sleep(0.8)
        cur = capture_screen()
        btn_txt = _ocr_compact_text(_crop_base_box(cur, 240, 1195, 480, 1270), upscale=2)
        if "保存" in btn_txt:
            save_ready = True
            screen = cur
            break

    if not save_ready:
        logger.warning("[DeckCfg] 复制后未检测到保存按钮")
        return False

    _tap_base_point(screen, 365, 1235, "保存复制后的卡组", log_prefix="DeckCfg")

    confirmed_deck_change = False
    for _ in range(10):
        check_execution_control()
        interruptible_sleep(0.9)
        cur = capture_screen()
        dialog_txt = _ocr_compact_text(_crop_base_box(cur, 80, 500, 640, 760), upscale=2)
        if "更改使用的卡组" in dialog_txt or "尚未设置" in dialog_txt:
            _tap_base_point(cur, 515, 705, "确认更改使用的卡组", log_prefix="DeckCfg")
            confirmed_deck_change = True
            interruptible_sleep(1.2)
            continue
        if "更改使用的角色" in dialog_txt:
            if equip_character:
                _tap_base_point(cur, 515, 705, "确认更改使用的角色", log_prefix="DeckCfg")
            else:
                _tap_base_point(cur, 205, 705, "暂不切换当前角色", log_prefix="DeckCfg")
            interruptible_sleep(1.8)
            break
        if "确认" in dialog_txt and "取消" in dialog_txt:
            _tap_base_point(cur, 515, 705, "确认卡组弹窗", log_prefix="DeckCfg")
            confirmed_deck_change = True
            interruptible_sleep(1.0)
            continue
        # When already editing on the active character, 更改使用的角色 dialog is omitted after deck confirm.
        if confirmed_deck_change or _is_deck_editor_screen(cur):
            break

    # Return cleanly back to 卡组编辑器 list view
    for _ in range(4):
        check_execution_control()
        cur = capture_screen()
        if _is_deck_editor_screen(cur):
            break
        if _has_bottom_back_button(cur):
            _tap_base_point(cur, 60, 1236, "返回卡组列表", log_prefix="DeckCfg")
            interruptible_sleep(1.5)
        else:
            interruptible_sleep(1.0)

    return True


def _ensure_current_character_has_fusion_deck(
    preferred_deck: str = PREFERRED_FARM_DECK_NAME,
    equip_fusion: bool = True,
) -> bool:
    """
    Called on the Character Screen for a non-max character.
    Ensures `preferred_deck` ('融合挂机') is configured in an unconfigured slot
    if missing, and equips it on this character when `equip_fusion=True`.
    Returns True if the character ends up with `preferred_deck` available (and equipped if requested),
    and leaves the UI back on Character Screen.
    """
    screen = capture_screen()
    active_deck = _read_character_active_deck_name(screen)
    if _is_fusion_deck_name(active_deck, preferred_deck):
        return True

    _tap_base_point(screen, 290, 68, "打开当前角色卡组编辑器", log_prefix="DeckCfg")
    editor_screen = None
    for _ in range(12):
        check_execution_control()
        interruptible_sleep(0.8)
        cur = capture_screen()
        if _is_deck_editor_screen(cur) and len(_find_deck_editor_rows(cur, y_max=1140)) >= 1:
            editor_screen = cur
            break

    if editor_screen is None:
        logger.warning("[DeckCfg] 未能打开卡组编辑器")
        return False

    result = False
    try:
        rows = _find_deck_editor_rows(editor_screen, y_max=1140)
        if not rows:
            logger.warning("[DeckCfg] 卡组编辑器中未识别到角色行")
            return False

        # Opening 卡组编辑器 from Character Screen always puts the active character at Row 1.
        target_row = rows[0]
        target_portrait = target_row["portrait"]
        existing_fusion = _row_find_fusion_slot(editor_screen, target_row, preferred_deck)

        if existing_fusion is not None:
            result = True
            if equip_fusion:
                _tap_base_point(
                    editor_screen,
                    existing_fusion["xc"],
                    existing_fusion["yc"],
                    f"打开已有{preferred_deck}以装备",
                    log_prefix="DeckCfg",
                )
                for _ in range(8):
                    check_execution_control()
                    interruptible_sleep(0.8)
                    cur = capture_screen()
                    left_btn = _crop_base_box(cur, 150, 1200, 355, 1265)
                    green_ratio = (
                        (left_btn[:, :, 1] > 140)
                        & (left_btn[:, :, 0] < 90)
                        & (left_btn[:, :, 2] < 90)
                    ).mean()
                    if green_ratio >= 0.30:
                        _tap_base_point(cur, 250, 1236, "点击设置角色以启用卡组", log_prefix="DeckCfg")
                        interruptible_sleep(1.5)
                        break
                    if not _is_deck_editor_screen(cur):
                        break
        else:
            has_empty = _row_find_empty_slot(editor_screen, target_row) is not None
            if not has_empty:
                logger.warning("[DeckCfg] 当前未满级角色无未配置(!)卡组空位，跳过配置")
                result = False
            else:
                result = _copy_fusion_deck_from_deck_editor(
                    target_portrait_rgb=target_portrait,
                    preferred_deck=preferred_deck,
                    equip_character=equip_fusion,
                )
    finally:
        # Always return back to Character Screen.
        for _ in range(5):
            check_execution_control()
            cur = capture_screen()
            if _is_character_screen(cur):
                break
            if _has_bottom_back_button(cur):
                _tap_base_point(cur, 60, 1236, "返回角色界面", log_prefix="DeckCfg")
                interruptible_sleep(1.5)
            else:
                interruptible_sleep(1.0)

    return result


def _enumerate_visible_world_picker_rows(screen) -> list[dict]:
    import numpy as np

    rgb = screen.convert("RGB")
    arr = np.asarray(rgb.resize((720, 1280)))
    # World Picker dark panel rows live inside y=665..1145, logos inside x=175..495.
    # Locked worlds (dimmed) have max < 130 and bright_frac < 0.05; unlocked logos have > 180 and >= 0.12.
    mid = arr[665:1145, 175:495]
    row_p95 = np.percentile(mid.max(axis=2), 95, axis=1)
    bright_frac = (mid.max(axis=2) > 120).mean(axis=1)
    is_logo = (row_p95 > 130) & (bright_frac > 0.08)

    bands = []
    start = None
    for idx, flag in enumerate(is_logo):
        y = 665 + idx
        if flag and start is None:
            start = y
        elif not flag and start is not None:
            if y - start >= 36:
                bands.append((start, y - 1))
            start = None
    if start is not None and (1145 - start >= 36):
        bands.append((start, 1144))

    rows = []
    for y1, y2 in bands:
        logo = arr[max(660, y1 - 4) : min(1150, y2 + 4), 175:495]
        check_area = arr[max(660, y1 - 6) : min(1150, y2 + 6), 35:125]
        is_current = bool(
            ((check_area[:, :, 0] > 200) & (check_area[:, :, 1] > 160) & (check_area[:, :, 2] < 80)).mean()
            >= 0.04
        )
        bright_ratio = float((logo.max(axis=2) > 155).mean())
        is_unlocked = bool(bright_ratio >= 0.10)
        ocr_name = _ocr_compact_text(logo, upscale=2).upper()
        is_rush = any(kw.replace(" ", "") in ocr_name for kw in RUSH_DUEL_WORLD_KEYWORDS)
        rows.append(
            {
                "y_center": (y1 + y2) // 2,
                "y1": y1,
                "y2": y2,
                "is_current": is_current,
                "is_unlocked": is_unlocked,
                "is_rush": is_rush,
                "ocr_name": ocr_name,
                "logo_patch": logo.copy(),
            }
        )
    return rows


def _match_world_logo_patches(gray_a, gray_b, threshold: float = 0.88) -> bool:
    import cv2

    if gray_a.shape[0] < 24 or gray_b.shape[0] < 24 or gray_a.shape[1] < 40 or gray_b.shape[1] < 40:
        return False
    # Compare shrunk core of gray_a against full gray_b (and vice-versa) to tolerate crop/scroll jitter.
    for tpl_src, img_src in ((gray_a, gray_b), (gray_b, gray_a)):
        core = tpl_src[8:-8, 16:-16]
        if core.shape[0] <= img_src.shape[0] and core.shape[1] <= img_src.shape[1] and core.shape[0] >= 8 and core.shape[1] >= 16:
            score = float(cv2.matchTemplate(img_src, core, cv2.TM_CCOEFF_NORMED).max())
            if score >= threshold:
                return True
    return False


def _collect_speed_duel_world_targets() -> list[dict]:
    """
    Open 世界选择 (更换系列) on Character Screen and discover all unlocked Speed Duel worlds.
    Walks from top to bottom via reproducible swipe steps, excluding Rush Duel tail worlds
    (SEVENS / GO RUSH!!) so we never leave Speed Duel format.
    """
    import cv2
    import numpy as np

    screen = capture_screen()
    if not _is_world_picker_open(screen):
        _tap_base_point(screen, 135, 75, "打开世界选择", log_prefix="CharSwitch")
        for _ in range(8):
            check_execution_control()
            interruptible_sleep(0.8)
            cur = capture_screen()
            if _is_world_picker_open(cur):
                screen = cur
                break

    if not _is_world_picker_open(screen):
        return []

    # Scroll cleanly to top first.
    for _ in range(3):
        prev_body = np.asarray(screen.convert("RGB").resize((720, 1280)))[665:1145, 175:495]
        _swipe_base_points(screen, 360, 720, 360, 1080, duration_ms=350, label="滚回世界列表顶部", log_prefix="CharSwitch")
        interruptible_sleep(0.7)
        nxt = capture_screen()
        nxt_body = np.asarray(nxt.convert("RGB").resize((720, 1280)))[665:1145, 175:495]
        screen = nxt
        if float(np.abs(nxt_body.astype(int) - prev_body.astype(int)).mean()) < 1.5:
            break

    # Collect pages step by step until reaching bottom.
    pages: list[tuple[int, list[dict]]] = []
    for scroll_count in range(6):
        cur_rows = _enumerate_visible_world_picker_rows(screen)
        pages.append((scroll_count, cur_rows))
        prev_body = np.asarray(screen.convert("RGB").resize((720, 1280)))[665:1145, 175:495]
        _swipe_base_points(screen, 360, 1020, 360, 720, duration_ms=380, label="向下滚动世界列表", log_prefix="CharSwitch")
        interruptible_sleep(0.8)
        nxt = capture_screen()
        nxt_body = np.asarray(nxt.convert("RGB").resize((720, 1280)))[665:1145, 175:495]
        screen = nxt
        if float(np.abs(nxt_body.astype(int) - prev_body.astype(int)).mean()) < 1.5:
            break

    # Exclude the last 2 bottom-most rows (SEVENS & GO RUSH!!) when the full list scrolled to bottom.
    bottom_rows = pages[-1][1] if pages else []
    rush_patches = [cv2.cvtColor(r["logo_patch"], cv2.COLOR_RGB2GRAY) for r in bottom_rows[-2:]] if len(bottom_rows) >= 2 else []

    targets = []
    seen_target_patches = []
    for sc, cur_rows in pages:
        for row in cur_rows:
            if not row["is_unlocked"] or row["is_rush"]:
                continue
            l_gray = cv2.cvtColor(row["logo_patch"], cv2.COLOR_RGB2GRAY)
            if any(_match_world_logo_patches(l_gray, rp) for rp in rush_patches):
                continue
            if any(_match_world_logo_patches(l_gray, sp) for sp in seen_target_patches):
                continue
            seen_target_patches.append(l_gray)
            targets.append(
                {
                    "scroll_steps": sc,
                    "y_center": row["y_center"],
                    "ocr_name": row["ocr_name"] or f"world_s{sc}_y{row['y_center']}",
                    "is_current": row["is_current"],
                }
            )

    _tap_base_point(screen, 60, 1225, "关闭世界选择", log_prefix="CharSwitch")
    interruptible_sleep(1.0)
    return targets


def _select_world_target_from_char_screen(target: dict) -> bool:
    import numpy as np

    screen = capture_screen()
    if not _is_world_picker_open(screen):
        _tap_base_point(screen, 135, 75, "打开世界选择切换", log_prefix="CharSwitch")
        for _ in range(8):
            check_execution_control()
            interruptible_sleep(0.8)
            cur = capture_screen()
            if _is_world_picker_open(cur):
                screen = cur
                break
    if not _is_world_picker_open(screen):
        return False

    for _ in range(3):
        prev_body = np.asarray(screen.convert("RGB").resize((720, 1280)))[665:1145, 175:495]
        _swipe_base_points(screen, 360, 720, 360, 1080, duration_ms=350, label="滚回顶部选择世界", log_prefix="CharSwitch")
        interruptible_sleep(0.6)
        nxt = capture_screen()
        nxt_body = np.asarray(nxt.convert("RGB").resize((720, 1280)))[665:1145, 175:495]
        screen = nxt
        if float(np.abs(nxt_body.astype(int) - prev_body.astype(int)).mean()) < 1.5:
            break

    for _ in range(int(target.get("scroll_steps", 0))):
        _swipe_base_points(screen, 360, 1020, 360, 720, duration_ms=380, label="滚动定位目标世界", log_prefix="CharSwitch")
        interruptible_sleep(0.8)
        screen = capture_screen()

    _tap_base_point(screen, 360, target["y_center"], f"选择世界_{target['ocr_name']}", log_prefix="CharSwitch")
    for _ in range(10):
        check_execution_control()
        interruptible_sleep(0.8)
        after = capture_screen()
        if _is_character_screen(after):
            return True
    return False


def _scan_current_world_characters(
    preferred_deck: str = PREFERRED_FARM_DECK_NAME,
    stop_on_first_non_max: bool = False,
    configure_missing_decks: bool = False,
) -> tuple[bool, int]:
    """
    Scan characters in the current world via the Character Screen carousel.
    When `stop_on_first_non_max=True` and `configure_missing_decks=False`,
    immediately keeps the first unmaxed character regardless of deck.
    Returns (selected_non_max: bool, newly_configured_count: int).
    """
    import numpy as np

    seen_patches = []
    configured_count = 0
    carousel_slots = (255, 395, 535, 665)

    screen = capture_screen()
    if not _is_character_screen(screen):
        return False, 0

    for swipe_idx in range(14):
        check_execution_control()
        screen = capture_screen()

        # First evaluate whichever character is currently displayed, plus each distinct bottom slot.
        candidates_taps = [None]
        arr_bottom = np.asarray(screen.convert("RGB").resize((720, 1280)))[1155:1245]
        for sx in carousel_slots:
            if arr_bottom[:, max(140, sx - 35) : min(715, sx + 35)].std() > 25.0:
                candidates_taps.append(sx)

        new_in_window = False
        for tap_x in candidates_taps:
            check_execution_control()
            if tap_x is not None:
                _tap_base_point(screen, tap_x, 1200, f"查看角色槽({tap_x})", log_prefix="CharSwitch")
                interruptible_sleep(0.75)
                screen = capture_screen()
                if not _is_character_screen(screen):
                    continue

            patch = _get_character_banner_patch(screen)
            if _is_seen_patch(patch, seen_patches):
                continue
            seen_patches.append(patch)
            new_in_window = True

            char_name = _read_character_name_text(screen)
            if is_character_screen_max_level(screen):
                logger.info("[CharSwitch] 角色 %s 已满级，跳过", char_name)
                continue

            logger.info("[CharSwitch] 发现未满级角色：%s", char_name)
            if stop_on_first_non_max and not configure_missing_decks:
                logger.info("[CharSwitch] 已切换至未满级角色 %s", char_name)
                return True, configured_count

            active_deck = _read_character_active_deck_name(screen)
            if _is_fusion_deck_name(active_deck, preferred_deck):
                if stop_on_first_non_max:
                    logger.info("[CharSwitch] 已选中未满级角色 %s（当前卡组：%s）", char_name, preferred_deck)
                    return True, configured_count
                continue

            if configure_missing_decks:
                had_or_copied = _ensure_current_character_has_fusion_deck(
                    preferred_deck=preferred_deck,
                    equip_fusion=True,
                )
                if had_or_copied:
                    configured_count += 1
                    screen = capture_screen()
                    if stop_on_first_non_max:
                        logger.info("[CharSwitch] 已为未满级角色 %s 配置并启用 %s", char_name, preferred_deck)
                        return True, configured_count
                else:
                    logger.warning("[CharSwitch] 角色 %s 无法配置 %s，继续查找其他角色", char_name, preferred_deck)

        if not new_in_window and swipe_idx > 0:
            break

        prev_strip = np.asarray(screen.convert("RGB").resize((720, 1280)))[1155:1250, 150:705]
        _swipe_base_points(screen, 595, 1200, 180, 1200, duration_ms=420, label="滚动角色列表", log_prefix="CharSwitch")
        interruptible_sleep(0.8)
        next_screen = capture_screen()
        next_strip = np.asarray(next_screen.convert("RGB").resize((720, 1280)))[1155:1250, 150:705]
        if float(np.abs(next_strip.astype(int) - prev_strip.astype(int)).mean()) < 2.0:
            break

    return False, configured_count


def configure_fusion_decks_for_all_non_max_characters(
    preferred_deck: str = PREFERRED_FARM_DECK_NAME,
    search_other_worlds: bool = True,
    preserve_current_if_non_max: bool = True,
) -> int:
    """
    Ensure every unlocked non-max Speed Duel character has `融合挂机` configured
    in an unconfigured ('!') deck slot (never overwriting configured decks).
    Checks the current world first, then other unlocked Speed Duel worlds.
    """
    logger.info("[DeckCfg] 开始检查所有未满级角色的默认卡组配置（%s）", preferred_deck)
    set_state_machine("CHAR_SETUP -> 配置未满级角色默认卡组")

    if not _open_character_screen_from_main():
        logger.warning("[DeckCfg] 未能打开角色界面，跳过批量卡组配置")
        return 0

    total_configured = 0
    try:
        orig_screen = capture_screen()
        orig_patch = _get_character_banner_patch(orig_screen)
        orig_is_max = is_character_screen_max_level(orig_screen)

        world_targets = _collect_speed_duel_world_targets() if search_other_worlds else []
        orig_world = next((w for w in world_targets if w["is_current"]), None)

        _, count_cur = _scan_current_world_characters(
            preferred_deck=preferred_deck,
            stop_on_first_non_max=False,
            configure_missing_decks=True,
        )
        total_configured += count_cur

        for world in world_targets:
            if world["is_current"]:
                continue
            logger.info("[DeckCfg] 检查其他世界未满级角色默认卡组：%s", world["ocr_name"])
            if _select_world_target_from_char_screen(world):
                _, cnt = _scan_current_world_characters(
                    preferred_deck=preferred_deck,
                    stop_on_first_non_max=False,
                    configure_missing_decks=True,
                )
                total_configured += cnt

        # Restore original non-max character if desired, or switch to a valid non-max character.
        if orig_world is not None and not orig_is_max and preserve_current_if_non_max:
            _select_world_target_from_char_screen(orig_world)
            cur = capture_screen()
            if _match_patch_corr(_get_character_banner_patch(cur), orig_patch) < 0.92:
                # Re-locate original character inside original world carousel.
                for _ in range(12):
                    check_execution_control()
                    for tap_x in (255, 395, 535, 665):
                        _tap_base_point(cur, tap_x, 1200, "定位原角色", log_prefix="DeckCfg")
                        interruptible_sleep(0.65)
                        cur = capture_screen()
                        if _match_patch_corr(_get_character_banner_patch(cur), orig_patch) >= 0.92:
                            break
                    if _match_patch_corr(_get_character_banner_patch(cur), orig_patch) >= 0.92:
                        break
                    _swipe_base_points(cur, 595, 1200, 180, 1200, duration_ms=420, label="滑动查找原角色", log_prefix="DeckCfg")
                    interruptible_sleep(0.8)
                    cur = capture_screen()
        elif orig_is_max:
            # Current character was already maxed: ensure we finish on a non-max character if one exists.
            if orig_world is not None:
                _select_world_target_from_char_screen(orig_world)
            found, _ = _scan_current_world_characters(
                preferred_deck=preferred_deck,
                stop_on_first_non_max=True,
                configure_missing_decks=True,
            )
            if not found:
                for world in world_targets:
                    if world["is_current"]:
                        continue
                    if _select_world_target_from_char_screen(world):
                        found, _ = _scan_current_world_characters(
                            preferred_deck=preferred_deck,
                            stop_on_first_non_max=True,
                            configure_missing_decks=True,
                        )
                        if found:
                            break
    finally:
        _return_to_main_page_cleanly()

    logger.info("[DeckCfg] 未满级角色默认卡组检查完成，本次新增/装备：%s", total_configured)
    return total_configured


def ensure_non_max_fusion_decks_once(preferred_deck: str = PREFERRED_FARM_DECK_NAME) -> None:
    global _fusion_decks_configured_once
    if not ENABLE_STARTUP_FUSION_DECK_SETUP:
        return
    with _fusion_deck_setup_lock:
        if _fusion_decks_configured_once:
            return
        configure_fusion_decks_for_all_non_max_characters(
            preferred_deck=preferred_deck,
            search_other_worlds=True,
            preserve_current_if_non_max=True,
        )
        _fusion_decks_configured_once = True


def switch_to_non_max_character(
    preferred_deck: str = PREFERRED_FARM_DECK_NAME,
    configure_missing_decks: bool = False,
) -> bool:
    """
    Switch to an unmaxed character (ignoring decks unless configure_missing_decks=True):
      1. Search the current world first;
      2. Only if every character in the current world is max level, search other Speed Duel worlds.
    Returns True if switched to a non-max character cleanly back on Main Page.
    """
    logger.info("[CharSwitch] 检测到当前角色已满级，开始在当前世界查找未满级角色")
    set_state_machine("CHAR_SWITCH -> 切换未满级角色")

    if not _return_to_main_page_cleanly():
        logger.warning("[CharSwitch] 无法回到主界面，中止切换角色")
        return False

    if not _open_character_screen_from_main():
        logger.warning("[CharSwitch] 无法打开角色界面，中止切换角色")
        _return_to_main_page_cleanly()
        return False

    try:
        switched, _ = _scan_current_world_characters(
            preferred_deck=preferred_deck,
            stop_on_first_non_max=True,
            configure_missing_decks=configure_missing_decks,
        )
        if switched:
            return _return_to_main_page_cleanly()

        logger.info("[CharSwitch] 当前世界所有角色均已满级（或无可用未满级角色），尝试切换到其他世界查找")
        world_targets = _collect_speed_duel_world_targets()
        for world in world_targets:
            if world["is_current"]:
                continue
            logger.info("[CharSwitch] 切换到世界 %s 查找未满级角色", world["ocr_name"])
            if not _select_world_target_from_char_screen(world):
                continue
            switched, _ = _scan_current_world_characters(
                preferred_deck=preferred_deck,
                stop_on_first_non_max=True,
                configure_missing_decks=configure_missing_decks,
            )
            if switched:
                return _return_to_main_page_cleanly()

        logger.warning("[CharSwitch] 所有已解锁高速决斗世界均未找到可切换的未满级角色")
        return False
    finally:
        _return_to_main_page_cleanly()


def _handle_post_duel_max_level_if_needed(stage_label: str) -> bool:
    if not ENABLE_AUTO_CHARACTER_SWITCH or not consume_last_duel_max_level():
        return False
    logger.info("[%s] 结算检测到角色已满级，自动切换未满级角色", stage_label)
    switch_to_non_max_character(configure_missing_decks=False)
    return True


# ============================================================
# Stage 1：路人
# ============================================================


def run_stage_1():
    if not start_stage(1):
        return

    ensure_non_max_fusion_decks_once()

    consecutive_no_duel = 0

    while True:
        wait_until_main_page(restart_on_activity=True)
        interruptible_sleep(POLL_INTERVAL)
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
            consecutive_no_duel += 1
            if consecutive_no_duel >= 3:
                logger.warning("[Stage1] 连续 %s 次未进入决斗，结束阶段一", consecutive_no_duel)
                return
            logger.info("[Stage1] 本次点击未进入决斗，重新检查主页面/路人 (%s/3)", consecutive_no_duel)
            continue

        consecutive_no_duel = 0

        finish_result = wait_and_finish_duel()
        _handle_post_duel_max_level_if_needed("Stage1")

        if finish_result == POST_MAIN_PAGE:
            logger.info("[Stage1] 已回到主页面，继续检查路人")
            continue

        # Stage1 正常不应回到传送门决斗页，但统一处理器允许返回该状态。
        logger.warning("[Stage1] 结算后进入传送门决斗页，结束阶段一避免误操作")
        return


# ============================================================
# Stage 2：传奇决斗者世界 1~9，当前保留 9 轮逻辑
# ============================================================


def finish_stage_2(max_exit_steps=6, close_world_list=True):
    for _ in range(max_exit_steps):
        check_execution_control()
        screen = capture_screen()

        if is_main_page(screen, restart_on_activity=True):
            logger.info("[Stage2] 已确认回到主界面")
            return True

        if is_legend_world_page(screen):
            if not close_world_list:
                return True
            logger.info("[Stage2] 检测到仍在世界流程中，点击切换世界返回主界面")
            click_roi_center("切换世界", screen)
            wait_until_main_page(restart_on_activity=True)
            return True

        if match_roi("人物对话界面识别", screen):
            logger.info("[Dialogue] 检测到剧情对话，点击下一步")
            click_roi_center("剧情_下一步", screen)
            continue

        if match_roi("退出", screen):
            logger.info("[Stage2] 检测到停留在子界面，点击退出返回")
            click_roi_center("退出", screen)
            continue

        if check_and_recover_network(screen):
            continue

        if _dismiss_unexpected_close_modal(screen):
            continue

        interruptible_sleep(POLL_INTERVAL)

    logger.warning("[Stage2] 未能自动返回主界面，停止 Stage 2 避免在非世界界面误点")
    return False


def ensure_stage_2_world_page(max_attempts=3):
    for _ in range(max_attempts):
        check_execution_control()
        screen = capture_screen()

        if is_legend_world_page(screen):
            return True

        if is_main_page(screen, restart_on_activity=True) and match_roi("切换世界", screen):
            logger.info("[Stage2] 当前在主界面，打开切换世界界面")
            click_roi_center("切换世界", screen)
            continue

        if match_roi("人物对话界面识别", screen):
            logger.info("[Dialogue] 检测到剧情对话，点击下一步")
            click_roi_center("剧情_下一步", screen)
            continue

        if match_roi("退出", screen):
            logger.info("[Stage2] 检测到误入子界面，点击退出尝试返回")
            click_roi_center("退出", screen)
            continue

        if check_and_recover_network(screen):
            continue

        if _dismiss_unexpected_close_modal(screen):
            continue

        interruptible_sleep(POLL_INTERVAL)

    return is_legend_world_page()


def run_stage_2():
    if not start_stage(2):
        return

    ensure_non_max_fusion_decks_once()
    wait_until_main_page(restart_on_activity=True)
    handle_main_page_pre_actions()
    click_roi_center("切换世界")

    # 按当前需求保留：Round 1~9，每轮 World 1~9，共 81 次世界检查。
    for round_number in range(1, 10):
        for world in range(1, 10):
            interruptible_sleep(POLL_INTERVAL)
            if not ensure_stage_2_world_page():
                logger.warning("[Stage2] 当前不在世界选择界面，结束阶段二避免卡在子界面")
                finish_stage_2()
                return

            logger.info("[Stage2] Round %s / World %s", round_number, world)
            set_state_machine(f"STAGE2 -> Round {round_number}/9 World {world}/9")

            target = f"传奇决斗者世界{world}负样本"

            # 保留当前实际运行逻辑：直接点击该世界目标 ROI。
            click_roi_center(target)

            # 等待人物对话/转场后进入自动决斗；若超过 3.5s 仍停留在世界列表页则提前跳过。
            entry_result = enter_auto_duel(
                idle_timeout=15.0,
                abort_if_screen=is_legend_world_page,
                abort_grace_seconds=3.5,
            )

            if entry_result == ENTRY_AUTO_STARTED:
                logger.info("[Stage2] 已进入自动决斗")
                finish_result = wait_and_finish_duel()
                _handle_post_duel_max_level_if_needed("Stage2")

                if finish_result == POST_PORTAL_PAGE:
                    logger.warning("[Stage2] 结算后进入传送门决斗页，结束阶段二避免误操作")
                    return

            elif entry_result == ENTRY_NO_RESOURCE:
                logger.info("[Stage2] 检测到资源不足/决斗宝珠不足，尝试返回主界面")
                finish_stage_2()
                return

            else:
                # 保留原来的 Stage2 业务分支：点击后没有进入决斗时，
                # 仅退出误入的子界面，保持在世界选择页或检查是否已回主界面。
                finish_stage_2(close_world_list=False)

                if is_main_page(restart_on_activity=True):
                    logger.info("[Stage2] 检测到已回到主界面，阶段二完成")
                    return

                logger.info("[Stage2] 未进入决斗，进入下一世界")
                continue

            # 9轮 × 9世界：只有 Round9 / World9 是最后一次。
            is_last_world = round_number == 9 and world == 9

            if not is_last_world:
                world_wait_deadline = time.monotonic() + 45.0
                reopened_world_list = False
                while time.monotonic() < world_wait_deadline:
                    check_execution_control()
                    screen = capture_screen()
                    if is_legend_world_page(screen):
                        reopened_world_list = True
                        break
                    if match_roi("切换世界", screen):
                        click_roi_center("切换世界", screen)
                        reopened_world_list = True
                        break
                    if match_roi("人物对话界面识别", screen):
                        logger.info("[Stage2] 决斗后触发剧情对话，点击下一步")
                        click_roi_center("剧情_下一步", screen)
                        continue
                    if check_and_recover_network(screen):
                        continue
                    if _dismiss_unexpected_close_modal(screen):
                        continue
                    handle_main_page_pre_actions()
                    interruptible_sleep(POLL_INTERVAL)
                if not reopened_world_list:
                    logger.warning("[Stage2] 等待切换世界超时，尝试返回主界面并结束 Stage 2")
                    finish_stage_2()
                    return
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

    ensure_non_max_fusion_decks_once()
    wait_until_main_page(restart_on_activity=True)
    handle_main_page_pre_actions()
    logger.info("[Stage3] 开始传送门")
    click_roi_center("传送门")

    portal_reentries = 0

    while True:
        # enter_auto_duel 会统一处理：
        # 传送门人物界面_决斗 / 人物对话 / 卡组选择 / 自动决斗 / 物品不足。
        entry_result = enter_auto_duel(
            idle_timeout=None,
            orb_refill_is_resource=False,
            auto_duel_negative_is_exit=True,
            abort_if_screen=is_main_page,
            abort_grace_seconds=5.0,
        )

        if entry_result == ENTRY_NO_DUEL and portal_reentries < 3 and is_main_page(restart_on_activity=False):
            portal_reentries += 1
            logger.info("[Stage3] 传送门被主界面事件/弹窗打断，重新进入传送门 (%s/3)", portal_reentries)
            handle_main_page_pre_actions()
            click_roi_center("传送门")
            continue

        portal_reentries = 0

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
            switched = _handle_post_duel_max_level_if_needed("Stage3")

            if finish_result == POST_PORTAL_PAGE:
                if switched:
                    wait_until_main_page(restart_on_activity=True)
                    handle_main_page_pre_actions()
                    click_roi_center("传送门")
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
        switched = _handle_post_duel_max_level_if_needed("Stage3")

        if finish_result == POST_PORTAL_PAGE:
            if switched:
                wait_until_main_page(restart_on_activity=True)
                handle_main_page_pre_actions()
                click_roi_center("传送门")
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


STAGE4_POST_TERMINALS = (
    ("stage4结束标志", POST_STAGE4_FINISHED),
    ("校色对战决斗", POST_ARENA_DUEL_PAGE),
    ("STAGE4_ARENA_HUB", POST_ARENA_HUB_PAGE),
)
STAGE4_TURN_END_ACTIONS = (
    "决斗进行中_我的回合选择_回合结束",
    "决斗进行中_我的回合选择_2以后回合结束",
)
STAGE4_FINISH_POPUP_ACTIONS = (
    ("决斗胜利_好", "决斗胜利_好"),
    ("决斗胜利_活动好_3倍", "决斗胜利_活动好_3倍"),
    ("决斗胜利_活动好", "决斗胜利_活动好"),
    ("活动得分_好", "活动得分_好"),
    ("决斗胜利_救援活动下一步", "决斗胜利_救援活动下一步"),
    ("任务提示关闭", "任务提示关闭"),
    ("战斗结束_好友列表_取消", "战斗结束_好友列表_取消"),
    ("查看无名决斗者卡组_取消", "查看无名决斗者卡组_取消"),
    ("决斗宝珠补充标识", "决斗宝珠补充页面关闭按钮"),
    ("广告", "广告"),
    ("出现信息", "出现信息_关闭"),
)
STAGE4_EXIT_RETRY_INTERVAL = 3.0
STAGE4_ORB_RESET_HOUR = 13
_STAGE4_END_TEMPLATE_CACHE = None
_STAGE4_ORB_LIMIT_CYCLE = None


def _current_orb_reset_cycle(now=None):
    """Return the daily cycle date anchored at 13:00 local time."""
    from datetime import datetime, timedelta

    current = now if now is not None else datetime.now()
    return (current - timedelta(hours=STAGE4_ORB_RESET_HOUR)).date()


def _load_stage4_end_template():
    global _STAGE4_END_TEMPLATE_CACHE
    if _STAGE4_END_TEMPLATE_CACHE is not None:
        return _STAGE4_END_TEMPLATE_CACHE

    import cv2
    import numpy as np

    tpl_path = manager.path("stage4结束标志") / "roi.png"
    tpl_bgr = cv2.imdecode(np.fromfile(str(tpl_path), dtype=np.uint8), cv2.IMREAD_COLOR)
    if tpl_bgr is None or tpl_bgr.size == 0:
        raise ValueError(f"无法读取 stage4结束标志 模板: {tpl_path}")
    config = manager.load("stage4结束标志")
    _STAGE4_END_TEMPLATE_CACHE = (tpl_bgr, config)
    return _STAGE4_END_TEMPLATE_CACHE


def is_stage4_orb_limit_reached(screen=None):
    """Detect whether Stage 4 daily 30 Tribute Orb limit notice is visible."""
    if screen is None:
        screen = capture_screen()

    if match_roi("stage4结束标志", screen):
        return True

    import cv2
    import numpy as np

    tpl_bgr, config = _load_stage4_end_template()
    base = config.get("base_resolution", {})
    base_w = max(1, int(base.get("width", 720)))
    base_h = max(1, int(base.get("height", 1280)))
    scale_x = screen.width / base_w
    scale_y = screen.height / base_h

    band_x1 = max(0, round(40 * scale_x))
    band_x2 = min(screen.width, round(680 * scale_x))
    band_y1 = max(0, round(560 * scale_y))
    band_y2 = min(screen.height, round(1140 * scale_y))

    screen_bgr = cv2.cvtColor(np.asarray(screen.convert("RGB")), cv2.COLOR_RGB2BGR)
    band = screen_bgr[band_y1:band_y2, band_x1:band_x2]

    target_w = max(1, round(tpl_bgr.shape[1] * scale_x))
    target_h = max(1, round(tpl_bgr.shape[0] * scale_y))
    if (target_w, target_h) != (tpl_bgr.shape[1], tpl_bgr.shape[0]):
        interp = cv2.INTER_AREA if target_w < tpl_bgr.shape[1] else cv2.INTER_LINEAR
        tpl_scaled = cv2.resize(tpl_bgr, (target_w, target_h), interpolation=interp)
    else:
        tpl_scaled = tpl_bgr

    if band.shape[1] < tpl_scaled.shape[1] or band.shape[0] < tpl_scaled.shape[0]:
        return False

    band_gray = cv2.cvtColor(band, cv2.COLOR_BGR2GRAY)
    tpl_gray = cv2.cvtColor(tpl_scaled, cv2.COLOR_BGR2GRAY)
    _, score_gray, _, _ = cv2.minMaxLoc(
        cv2.matchTemplate(band_gray, tpl_gray, cv2.TM_CCOEFF_NORMED)
    )

    # Red channel isolates bright white/gold notice text regardless of blue background beams.
    band_text = (band[:, :, 2] >= 200).astype(np.uint8) * 255
    tpl_text = (tpl_scaled[:, :, 2] >= 200).astype(np.uint8) * 255
    _, score_text, _, _ = cv2.minMaxLoc(
        cv2.matchTemplate(band_text, tpl_text, cv2.TM_CCOEFF_NORMED)
    )

    matched = float(score_gray) >= 0.85 or float(score_text) >= 0.78
    if matched:
        logger.info(
            "[Stage4] 检测到敬意宝珠已达本日上限（30个）(gray=%.2f, text=%.2f)",
            score_gray,
            score_text,
        )
    return matched
STAGE4_CHARACTER_CANDIDATES = (
    ("暗貘良", 585, 235),
    ("暗游戏", 135, 235),
    ("海马", 285, 235),
    ("游城十代", 135, 385),
)


def _tap_base_point(screen, base_x, base_y, label, log_prefix="Stage4"):
    tap_x = int(screen.width * (base_x / 720))
    tap_y = int(screen.height * (base_y / 1280))
    logger.info("[%s] 点击坐标 (%s, %s) -> %s", log_prefix, tap_x, tap_y, label)
    run_adb("shell", "input", "tap", str(tap_x), str(tap_y))


def select_stage_4_character(candidate_index=0):
    name, cx, cy = STAGE4_CHARACTER_CANDIDATES[
        candidate_index % len(STAGE4_CHARACTER_CANDIDATES)
    ]
    logger.info("[Stage4] 切换角色卡组对战角色为：%s", name)
    screen = capture_screen()
    _tap_base_point(screen, 495, 1235, "选择使用角色")
    interruptible_sleep(3.5)

    screen = capture_screen()
    _tap_base_point(screen, 655, 1065, "全系列角色列表")
    interruptible_sleep(2.0)

    screen = capture_screen()
    _tap_base_point(screen, cx, cy, f"选择角色_{name}")
    interruptible_sleep(1.5)

    screen = capture_screen()
    _tap_base_point(screen, 360, 1155, "确认或关闭角色选择")
    interruptible_sleep(2.5)

    for _ in range(5):
        check_execution_control()
        screen = capture_screen()
        if match_roi("校色对战决斗", screen):
            return True
        if match_roi("人物对话界面识别", screen):
            logger.info("[Dialogue] 检测到剧情对话，点击下一步")
            click_roi_center("剧情_下一步", screen)
            continue

        if match_roi("退出", screen):
            click_roi_center("退出")
            interruptible_sleep(2.0)
            continue
        interruptible_sleep(1.0)

    return match_roi("校色对战决斗")


def _find_stage4_banner_point(screen) -> tuple[int, int] | None:
    """Locate 角色卡组对战 banner anywhere inside the vertical PvP banner list."""
    import cv2

    config = manager.load("角色卡组对战标识")
    base = config.get("base_resolution", {})
    base_w = max(1, int(base.get("width", screen.width)))
    base_h = max(1, int(base.get("height", screen.height)))
    scale_x = screen.width / base_w
    scale_y = screen.height / base_h

    _, tpl_bgr = matcher._load_template(manager.path("角色卡组对战标识") / "roi.png")
    target_w = max(1, round(tpl_bgr.shape[1] * scale_x))
    target_h = max(1, round(tpl_bgr.shape[0] * scale_y))
    if (target_w, target_h) != (tpl_bgr.shape[1], tpl_bgr.shape[0]):
        tpl_bgr = cv2.resize(tpl_bgr, (target_w, target_h), interpolation=cv2.INTER_AREA)
    tpl_gray = cv2.cvtColor(tpl_bgr, cv2.COLOR_BGR2GRAY)

    x2 = min(screen.width, round(500 * scale_x))
    # Skip top y < 145 where 角色卡组对战 sub-page title header (y_center~199) sits.
    y1 = max(0, round(140 * scale_y))
    y2 = min(screen.height, round(1180 * scale_y))
    crop_bgr = matcher._crop_search(screen, 0, y1, x2, y2)
    if crop_bgr.shape[0] < tpl_gray.shape[0] or crop_bgr.shape[1] < tpl_gray.shape[1]:
        return None
    crop_gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)
    res = cv2.matchTemplate(crop_gray, tpl_gray, cv2.TM_CCOEFF_NORMED)
    _, score, _, loc = cv2.minMaxLoc(res)
    if float(score) < float(config.get("matcher", {}).get("threshold", config.get("threshold", 0.85))):
        return None
    cx = int(loc[0] + target_w // 2)
    cy = int(y1 + loc[1] + target_h // 2)
    if cy < round(215 * scale_y):
        return None
    return (cx, cy)


def _is_stage4_arena_hub_page(screen) -> bool:
    """Return True when the screen shows the PvP Arena hub containing 角色卡组对战."""
    if screen is None:
        return False
    return (
        match_roi("角色卡组对战标识", screen)
        or match_roi("角色卡组对战标识2", screen)
        or (_find_stage4_banner_point(screen) is not None)
    )


def enter_stage_4_duel(idle_timeout=30.0, ensure_character=False, character_index=0):
    last_activity = time.monotonic()
    last_banner_tap = 0.0
    character_switched = not ensure_character

    while True:
        check_execution_control()
        screen = capture_screen()

        if is_stage4_orb_limit_reached(screen):
            logger.info("[Stage4] 进入对战前检测到 stage4结束标志")
            return POST_STAGE4_FINISHED

        if match_roi("校色对战决斗", screen):
            if not character_switched:
                character_switched = True
                if select_stage_4_character(character_index):
                    last_activity = time.monotonic()
                    continue
            logger.info("[Stage4] 点击校色对战决斗")
            click_roi_center("校色对战决斗", screen)
            return True

        now = time.monotonic()
        if (now - last_banner_tap) >= 5.0:
            for marker_name in ("角色卡组对战标识", "角色卡组对战标识2"):
                if match_roi(marker_name, screen):
                    logger.info("[Stage4] 点击%s", marker_name)
                    click_roi_center(marker_name, screen, wait_seconds=2.5)
                    last_activity = time.monotonic()
                    last_banner_tap = last_activity
                    break
            else:
                marker_name = None

            if marker_name is not None:
                continue

            dynamic_pt = _find_stage4_banner_point(screen)
            if dynamic_pt is not None:
                tx, ty = dynamic_pt
                logger.info("[Stage4] 动态定位角色卡组对战入口 -> (%s, %s)", tx, ty)
                run_adb("shell", "input", "tap", str(tx), str(ty))
                last_activity = time.monotonic()
                last_banner_tap = last_activity
                interruptible_sleep(2.5)
                continue

        if _dismiss_unexpected_close_modal(screen):
            last_activity = time.monotonic()
            continue

        popup_handled = False
        for detect_name, click_name in STAGE4_FINISH_POPUP_ACTIONS:
            if match_roi(detect_name, screen):
                logger.info("[Stage4] 进入前弹窗 %s -> %s", detect_name, click_name)
                click_roi_center(click_name, screen)
                last_activity = time.monotonic()
                popup_handled = True
                break
        if popup_handled:
            continue

        if is_main_page(screen, restart_on_activity=False):
            logger.info("[Stage4] 仍在主界面，重新点击竞技场入口")
            click_roi_center("竞技场", screen)
            last_activity = time.monotonic()
            continue

        if check_and_recover_network(screen):
            last_activity = time.monotonic()
            continue

        if idle_timeout is not None and (time.monotonic() - last_activity) >= idle_timeout:
            logger.warning("[Stage4] 超过 %s 秒未检测到竞技场入口，退出阶段四", idle_timeout)
            return False

        interruptible_sleep(POLL_INTERVAL)


STAGE4_DISCARD_CARD_POINTS = (
    (128, 831),
    (282, 831),
    (438, 831),
    (592, 831),
)


def _is_discard_confirm_ready(screen):
    import numpy as np

    roi = manager.get_scaled_rect("决斗中_丢弃卡牌_确认", *screen.size)
    x1, y1 = max(0, roi["x"]), max(0, roi["y"])
    x2 = min(screen.width, roi["x"] + roi["width"])
    y2 = min(screen.height, roi["y"] + roi["height"])
    crop = np.asarray(screen.convert("RGB"))[y1:y2, x1:x2]
    if crop.size == 0:
        return False
    blue_minus_red = float(crop[:, :, 2].mean()) - float(crop[:, :, 0].mean())
    return blue_minus_red >= 35.0


def handle_stage4_discard(screen):
    """Select hand card(s) and confirm when Duel Links prompts to discard down to hand limit."""
    if not (match_roi("决斗中_丢弃卡牌", screen) or match_roi("决斗中_丢弃卡牌_确认", screen)):
        return False

    logger.info("[Stage4] 检测到手卡丢弃提示，自动选择手卡并确认")
    if _is_discard_confirm_ready(screen):
        click_roi_center("决斗中_丢弃卡牌_确认", screen)
        return True

    for idx, (base_x, base_y) in enumerate(STAGE4_DISCARD_CARD_POINTS):
        if idx == 0:
            click_roi_center("决斗中_丢弃卡牌_第一张", screen, wait_seconds=0.6)
        else:
            _tap_base_point(screen, base_x, base_y, f"丢弃手卡第{idx + 1}张")
            interruptible_sleep(0.6)

        fresh = capture_screen()
        if not (match_roi("决斗中_丢弃卡牌", fresh) or match_roi("决斗中_丢弃卡牌_确认", fresh)):
            return True
        if _is_discard_confirm_ready(fresh):
            click_roi_center("决斗中_丢弃卡牌_确认", fresh)
            return True

    click_roi_center("决斗中_丢弃卡牌_确认", screen)
    return True


def play_stage_4_duel_until_victory(entry_timeout=60.0):
    set_state_machine("STAGE4_DUEL -> 竞技场对战中")
    duel_started = False
    wait_start = time.monotonic()
    transition_wait_start = wait_start

    while True:
        check_execution_control()
        screen = capture_screen()

        if match_roi("决斗胜利_好", screen):
            logger.info("[Stage4] 检测到决斗胜利")
            return "VICTORY"

        if is_stage4_orb_limit_reached(screen):
            logger.info("[Stage4] 检测到 stage4结束标志")
            return POST_STAGE4_FINISHED

        if not match_roi("决斗进行中_标识", screen):
            if is_main_page(screen, restart_on_activity=False):
                logger.warning("[Stage4] 检测到已回到主界面，退出竞技场对战等待")
                return POST_MAIN_PAGE
            now = time.monotonic()
            if (
                not duel_started
                and entry_timeout is not None
                and (now - wait_start) >= entry_timeout
            ):
                if match_roi("校色对战决斗", screen):
                    logger.warning(
                        "[Stage4] 点击决斗后 %s 秒仍在对战入口页，尝试关闭异常弹窗",
                        entry_timeout,
                    )
                    _tap_base_point(screen, 360, 560, "弹窗确认好")
                    interruptible_sleep(1.5)
                    return "ENTRY_TIMEOUT"
                if (now - transition_wait_start) < max(entry_timeout * 2.0, 120.0):
                    logger.info("[Stage4] 正在匹配或加载进入对局，继续等待")
                    wait_start = now
                    interruptible_sleep(POLL_INTERVAL)
                    continue
                logger.warning("[Stage4] 超过最长等待时间仍未进入对战")
                return "ENTRY_TIMEOUT"
            check_and_recover_network(screen)
            interruptible_sleep(POLL_INTERVAL)
            continue

        duel_started = True

        if handle_stage4_discard(screen):
            continue

        if match_roi("决斗进行中_返回", screen):
            logger.info("[Stage4] 点击决斗进行中_返回")
            click_roi_center("决斗进行中_返回", screen)
            continue

        if match_roi("决斗进行中_对手回合", screen):
            logger.info("[Stage4] 对手回合，继续等待")
            interruptible_sleep(POLL_INTERVAL)
            continue

        handled = False
        for action_name in STAGE4_TURN_END_ACTIONS:
            if match_roi(action_name, screen):
                logger.info("[Stage4] 点击回合结束：%s", action_name)
                click_roi_center(action_name, screen)
                handled = True
                break

        if handled:
            continue

        if match_roi("决斗进行中_我的回合", screen) and match_roi("决斗进行中_我的回合选择", screen):
            logger.info("[Stage4] 点击我的回合选择")
            click_roi_center("决斗进行中_我的回合选择", screen)
            continue

        if check_and_recover_network(screen):
            continue

        logger.info("[Stage4] 决斗中未命中可点击按钮，执行通用推进点击")
        click_screen_top_fifth(screen)


def finish_stage_4():
    """
    Stage 4 检测到 `stage4结束标志` 后的结束收尾流程：
      1. 检测并点击“决斗结束下一步 / 决斗胜利_下一步”；
      2. 处理结算/活动/任务弹窗并在动画卡顿时轻触顶部推进；
      3. 持续检测并点击“退出”，直到确认回到主界面画面。
    """
    set_state_machine("STAGE4_FINISH -> 等待点击决斗结束下一步")
    next_clicked = False
    exit_clicks = 0
    last_exit_click_time = 0.0
    exit_was_hidden_since_click = True
    unknown_misses = 0
    transition_skips = 0

    while True:
        check_execution_control()
        screen = capture_screen()

        # 结束流程只需确认回到主界面，避免被活动传奇决斗者弹窗触发重启 Stage 4。
        if is_main_page(screen, restart_on_activity=False):
            set_state_machine("STAGE4_FINISH -> 已回到主界面")
            return

        next_roi = next(
            (name for name in ("决斗结束下一步", "决斗胜利_下一步") if match_roi(name, screen)),
            None,
        )
        if next_roi:
            logger.info("[Stage4] 结束流程：检测到%s，点击", next_roi)
            set_state_machine(f"STAGE4_FINISH -> 点击{next_roi}")
            click_roi_center(next_roi, screen)
            next_clicked = True
            exit_was_hidden_since_click = True
            unknown_misses = 0
            continue

        if match_roi("人物对话界面识别", screen):
            logger.info("[Dialogue] 检测到剧情对话，点击下一步")
            click_roi_center("剧情_下一步", screen)
            continue

        if match_roi("退出", screen):
            now = time.monotonic()
            unknown_misses = 0
            if (
                exit_was_hidden_since_click
                or (now - last_exit_click_time) >= STAGE4_EXIT_RETRY_INTERVAL
            ):
                exit_clicks += 1
                logger.info("[Stage4] 结束流程：检测到退出，执行第 %s 次点击", exit_clicks)
                set_state_machine(f"STAGE4_FINISH -> 点击退出 (第 {exit_clicks} 次)")
                click_roi_center("退出", screen)
                next_clicked = True
                last_exit_click_time = time.monotonic()
                exit_was_hidden_since_click = False
            else:
                logger.info("[Stage4] 结束流程：退出按钮仍存在，等待界面跳转")
                set_state_machine(f"STAGE4_FINISH -> 等待退出响应 (已点 {exit_clicks} 次)")
                interruptible_sleep(POLL_INTERVAL)
            continue

        if exit_clicks > 0 and not exit_was_hidden_since_click:
            logger.info("[Stage4] 结束流程：退出按钮已消失，继续等待页面加载或主界面")
            exit_was_hidden_since_click = True

        popup_handled = False
        for detect_name, click_name in STAGE4_FINISH_POPUP_ACTIONS:
            if match_roi(detect_name, screen):
                logger.info("[Stage4] 结束流程：%s -> %s", detect_name, click_name)
                click_roi_center(click_name, screen)
                popup_handled = True
                unknown_misses = 0
                break

        if popup_handled:
            continue

        if match_roi("校色对战决斗", screen):
            exit_clicks += 1
            logger.info("[Stage4] 结束流程：位于角色卡组对战页，点击主页按钮返回 (第 %s 次)", exit_clicks)
            _tap_base_point(screen, 665, 1235, "角色卡组对战主页")
            unknown_misses = 0
            interruptible_sleep(POLL_INTERVAL)
            continue

        if check_and_recover_network(screen):
            unknown_misses = 0
            continue

        if _dismiss_unexpected_close_modal(screen):
            unknown_misses = 0
            continue

        if handle_main_page_activity_legend(screen):
            unknown_misses = 0
            continue

        if _is_transition_loading_screen(screen) and transition_skips < 5:
            transition_skips += 1
            interruptible_sleep(POLL_INTERVAL)
            continue

        transition_skips = 0

        unknown_misses += 1
        if unknown_misses >= TOP_QUARTER_FALLBACK_MISSES:
            logger.info("[Stage4] 结束流程：未命中已知按钮，执行顶部推进点击")
            click_screen_top_fifth(screen)
            unknown_misses = 0
            continue

        if next_clicked:
            set_state_machine(f"STAGE4_FINISH -> 等待退出或主界面 (已点退出 {exit_clicks} 次)")
        interruptible_sleep(POLL_INTERVAL)


def _mark_stage4_orb_limit_reached():
    global _STAGE4_ORB_LIMIT_CYCLE
    _STAGE4_ORB_LIMIT_CYCLE = _current_orb_reset_cycle()
    logger.info(
        "[Stage4] 敬意宝珠已达本日上限（30个），已退出 Stage 4 返回主界面 (cycle=%s)",
        _STAGE4_ORB_LIMIT_CYCLE,
    )


def run_stage_4(skip_if_daily_capped=False):
    global _STAGE4_ORB_LIMIT_CYCLE

    if skip_if_daily_capped and _STAGE4_ORB_LIMIT_CYCLE == _current_orb_reset_cycle():
        logger.info("[Stage4] 本日周期内敬意宝珠已达 30 个上限，跳过本轮 Stage 4 保持在主界面")
        return

    if not start_stage(4):
        return

    handle_main_page_pre_actions()
    logger.info("[Stage4] 开始竞技场")
    click_roi_center("竞技场")

    character_index = 0
    character_selected = False
    fallback_switches = 0

    while True:
        entered = enter_stage_4_duel(
            ensure_character=not character_selected,
            character_index=character_index,
        )
        if entered == POST_STAGE4_FINISHED:
            finish_stage_4()
            _mark_stage4_orb_limit_reached()
            return
        if not entered:
            finish_stage_4()
            logger.info("[Stage4] 未进入竞技场对战，阶段四结束")
            return

        character_selected = True
        duel_status = play_stage_4_duel_until_victory()
        if duel_status == POST_MAIN_PAGE:
            logger.info("[Stage4] 已回到主界面，阶段四完成")
            return
        if duel_status == "ENTRY_TIMEOUT":
            if (
                fallback_switches < len(STAGE4_CHARACTER_CANDIDATES) - 1
                and match_roi("校色对战决斗")
            ):
                fallback_switches += 1
                character_index += 1
                character_selected = False
                logger.warning("[Stage4] 当前角色可能不可用，尝试切换下一候选角色")
                continue
            finish_stage_4()
            logger.info("[Stage4] 未能进入竞技场对战，已安全退出阶段四")
            return
        if duel_status == POST_STAGE4_FINISHED:
            finish_stage_4()
            _mark_stage4_orb_limit_reached()
            return

        finish_result = wait_and_finish_duel(
            extra_terminals=STAGE4_POST_TERMINALS,
            victory_already_visible=True,
            unknown_fallback_roi="退出",
        )

        if finish_result == POST_STAGE4_FINISHED:
            logger.info("[Stage4] 检测到 stage4结束标志，进入结束流程")
            finish_stage_4()
            _mark_stage4_orb_limit_reached()
            return

        if finish_result == POST_ARENA_DUEL_PAGE:
            logger.info("[Stage4] 已回到校色对战决斗界面，继续下一场")
            continue

        if finish_result == POST_ARENA_HUB_PAGE:
            logger.info("[Stage4] 已回到竞技场入口列表，重新进入校色对战")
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
            interruptible_sleep(4)
            continue
        if click_if_match("决斗中_发动效果", screen):
            interruptible_sleep(4)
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
    set_state_machine("STAGE6_DUEL -> 手动决斗中")
    while True:
        check_execution_control()
        if stage_6_confirm_battle_error():
            continue

        screen = capture_screen()

        if match_roi("决斗胜利_好", screen):
            logger.info("[Stage6] 检测到决斗胜利")
            return

        if not match_roi("决斗进行中_标识", screen):
            if match_roi("超速决斗", screen):
                logger.info("[Stage6] 检测到超速决斗入口，点击并继续等待")
                click_roi_center("超速决斗", screen)
                continue
            check_and_recover_network(screen)
            interruptible_sleep(POLL_INTERVAL)
            continue

        if match_roi("决斗进行中_对手回合", screen):
            logger.info("[Stage6] 对手回合，继续等待")
            interruptible_sleep(POLL_INTERVAL)
            continue

        if not match_roi("决斗进行中_我的回合选择", screen):
            if not check_and_recover_network(screen):
                logger.info("[Stage6] 决斗中未命中我的回合选择，执行通用推进点击")
                click_screen_top_fifth(screen)
            else:
                interruptible_sleep(POLL_INTERVAL)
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

        interruptible_sleep(POLL_INTERVAL)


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

        if check_and_recover_network(screen):
            continue

        interruptible_sleep(POLL_INTERVAL)


def run_stage_5():
    if not start_stage(5):
        return

    ensure_non_max_fusion_decks_once()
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
        if _handle_post_duel_max_level_if_needed("Stage5"):
            click_stage_5_event_entry()
            enter_stage_5_duel()
            continue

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

        if check_and_recover_network(screen):
            continue

        interruptible_sleep(POLL_INTERVAL)


def run_stage_7():
    if not start_stage(7):
        return

    ensure_non_max_fusion_decks_once()
    wait_until_main_page(restart_on_activity=True)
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
        if _handle_post_duel_max_level_if_needed("Stage7"):
            wait_until_main_page(restart_on_activity=True)
            handle_main_page_pre_actions()
            click_roi_center("主页事件入口")
            continue

        if finish_result == POST_DUEL_ROAD_PAGE:
            logger.info("[Stage7] 已回到决斗之路页面，继续下一场")
            continue

        logger.warning("[Stage7] 结算后进入非决斗之路页面：%s，结束阶段七", finish_result)
        return


# ============================================================
# Stage 0 / 自定义组合循环执行入口
# ============================================================


STAGE_RUNNERS: dict[int, Callable[[], None]] = {
    1: run_stage_1,
    2: run_stage_2,
    3: run_stage_3,
    4: run_stage_4,
    5: run_stage_5,
    6: run_stage_6,
    7: run_stage_7,
}


def shutdown_windows():
    logger.info("[Shutdown] 任务全部完成，30秒后关闭 Windows；点击停止或按 Ctrl+C 可取消")
    interruptible_sleep(
        30,
        on_tick=lambda rem: set_state_machine(f"SHUTDOWN -> 关机倒计时 ({int(rem)}s)"),
    )
    subprocess.run(["shutdown", "/s", "/t", "0"], check=True, timeout=15, **_subprocess_kwargs())


def format_loop_summary(stages: list[int] | tuple[int, ...]) -> str:
    return "→".join(str(s) for s in stages)


def run_custom_loop(
    stages: list[int] | tuple[int, ...],
    rounds: int = 2,
    rest_minutes: float = 5.0,
    auto_shutdown: bool = False,
):
    with runtime_execution_lock():
        return _run_custom_loop_impl(
            stages,
            rounds=rounds,
            rest_minutes=rest_minutes,
            auto_shutdown=auto_shutdown,
        )


def _run_custom_loop_impl(
    stages: list[int] | tuple[int, ...],
    rounds: int = 2,
    rest_minutes: float = 5.0,
    auto_shutdown: bool = False,
):
    sequence = [int(s) for s in stages]
    if not sequence:
        raise ValueError("自定义组合循环至少需要选择一个阶段")
    invalid = [s for s in sequence if s not in STAGE_RUNNERS]
    if invalid:
        raise ValueError(f"包含无效阶段编号：{invalid}")

    rounds = max(0, int(rounds))
    rest_minutes = max(0.0, float(rest_minutes))
    seq_arrows = " -> ".join(f"Stage {s}" for s in sequence)
    mode_text = f"自定义组合循环 ({format_loop_summary(sequence)})"

    update_runtime_state(
        mode_text=mode_text,
        run_state="running",
        round_current=1,
        round_total=rounds,
        step_current=0,
        step_total=len(sequence),
        state_machine="CUSTOM_LOOP -> 启动中",
    )
    logger.info(
        "[CustomLoop] 开始执行自定义组合循环：%s（轮次：%s，轮间休眠：%s 分钟，结束后关机：%s）",
        seq_arrows,
        "无限" if rounds == 0 else rounds,
        rest_minutes,
        "是" if auto_shutdown else "否",
    )

    round_number = 0
    while rounds == 0 or round_number < rounds:
        check_execution_control()
        round_number += 1
        logger.info(
            "[CustomLoop] 开始第 %s 轮%s：%s",
            round_number,
            "" if rounds == 0 else f" / 共 {rounds} 轮",
            seq_arrows,
        )

        for step_index, stage_id in enumerate(sequence, start=1):
            check_execution_control()
            meta = STAGE_METADATA.get(stage_id, {})
            update_runtime_state(
                mode_text=mode_text,
                stage_id=stage_id,
                stage_label=format_stage_label(stage_id),
                run_state="running",
                round_current=round_number,
                round_total=rounds,
                step_current=step_index,
                step_total=len(sequence),
                state_machine=f"STAGE{stage_id} -> 准备执行",
            )
            logger.info(
                "[CustomLoop] 第 %s 轮步骤 %s/%s：启动 Stage %s (%s)",
                round_number,
                step_index,
                len(sequence),
                stage_id,
                meta.get("name", f"Stage {stage_id}"),
            )
            if stage_id == 4:
                run_stage_until_no_restart(stage_id, lambda: run_stage_4(skip_if_daily_capped=True))
            else:
                run_stage_until_no_restart(stage_id, STAGE_RUNNERS[stage_id])
            logger.info(
                "[CustomLoop] Stage %s (%s) 执行完毕",
                stage_id,
                meta.get("short_name", f"Stage {stage_id}"),
            )

        has_next_round = rounds == 0 or round_number < rounds
        if has_next_round and rest_minutes > 0:
            total_sleep_seconds = rest_minutes * 60.0
            logger.info(
                "[CustomLoop] 第 %s 轮完成，轮间休眠 %s 分钟后开始下一轮",
                round_number,
                rest_minutes,
            )

            def _sleep_tick(remaining_sec: float) -> None:
                mins, secs = divmod(max(0, int(remaining_sec)), 60)
                set_state_machine(f"SLEEP -> 轮间休眠中 (剩余 {mins:02d}:{secs:02d})")

            interruptible_sleep(total_sleep_seconds, on_tick=_sleep_tick)

    logger.info("[CustomLoop] 自定义组合循环全部完成")
    set_state_machine("COMPLETED -> 自定义循环已完成")
    if auto_shutdown and rounds > 0:
        shutdown_windows()


def run_stage_0():
    run_custom_loop([1, 2, 4], rounds=2, rest_minutes=5, auto_shutdown=False)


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
        **STAGE_RUNNERS,
    }

    reset_execution_control()
    if stage != 0:
        update_runtime_state(
            mode_text=f"单阶段运行 (Stage {stage})",
            stage_id=stage,
            stage_label=format_stage_label(stage),
            run_state="running",
            round_current=1,
            round_total=1,
            step_current=1,
            step_total=1,
            state_machine=f"STAGE{stage} -> 启动中",
        )

    try:
        with runtime_execution_lock():
            if stage == 0:
                run_stage_0()
            else:
                run_stage_until_no_restart(stage, stage_map[stage])
        logger.info("[Menu] Stage%s 本次执行结束", stage)
        update_runtime_state(run_state="idle", state_machine="COMPLETED -> 执行完成")
        return True

    except StopRequested:
        logger.info("[Menu] Stage%s 已停止", stage)
        update_runtime_state(run_state="idle", state_machine="STOPPED -> 已停止")
        return False

    except KeyboardInterrupt:
        logger.info("[Menu] Stage%s 已手动停止", stage)
        update_runtime_state(run_state="idle", state_machine="STOPPED -> 已手动停止")
        return False

    except SystemExit as error:
        # 网络恢复达到上限仍失败等旧逻辑会抛 SystemExit。
        # 这里拦截，避免整个程序退出，让用户回到阶段菜单重新选择。
        message = str(error) or "脚本请求终止当前阶段"
        logger.error("[Menu] Stage%s 执行失败：%s", stage, message)
        update_runtime_state(run_state="error", state_machine=f"ERROR -> {message}")
        print(f"执行失败：{message}")
        return False

    except Exception as error:
        # 包括 ADB、ROI、模板、文件、子进程等运行错误。
        logger.exception("[Menu] Stage%s 执行失败：%s", stage, error)
        update_runtime_state(run_state="error", state_machine=f"ERROR -> {error}")
        print(f"执行失败：{error}")
        return False


def parse_loop_arg(value: str) -> list[int]:
    parts = [item.strip() for item in value.split(",") if item.strip()]
    stages = []
    for part in parts:
        try:
            stage_id = int(part)
        except ValueError as error:
            raise argparse.ArgumentTypeError(f"无效阶段编号：{part}") from error
        if stage_id not in STAGE_RUNNERS:
            raise argparse.ArgumentTypeError(f"阶段编号必须在 1~7 之间：{stage_id}")
        stages.append(stage_id)
    if not stages:
        raise argparse.ArgumentTypeError("--loop 至少需要一个阶段编号，例如 --loop 1,2,4")
    return stages


def main():
    global ADB, DEVICE, device_is_explicit, manager

    parser = argparse.ArgumentParser(
        description="独立运行决斗链接挂机阶段；支持 CLI 交互、单次运行、自定义循环与桌面 GUI"
    )
    parser.add_argument("stage", nargs="?", type=int, choices=(0, 1, 2, 3, 4, 5, 6, 7))
    parser.add_argument("--adb", default=ADB)
    parser.add_argument("--device", help="ADB 设备序列号；默认自动发现在线设备")
    parser.add_argument("--db", type=Path, default=DB)
    parser.add_argument(
        "--once",
        action="store_true",
        help="执行指定阶段后退出，不等待按键或进入交互菜单",
    )
    parser.add_argument(
        "--gui",
        action="store_true",
        help="启动 Duel Stages Assistant v2.0 图形界面",
    )
    parser.add_argument(
        "--loop",
        type=parse_loop_arg,
        help="自定义组合循环阶段序列，逗号分隔，例如 --loop 1,2,4 或 --loop 1,5,7",
    )
    parser.add_argument("--rounds", type=int, default=2, help="自定义循环轮次（0为无限）")
    parser.add_argument("--rest", type=float, default=5.0, help="自定义循环轮间休眠分钟数")
    parser.add_argument("--shutdown", action="store_true", help="自定义循环完成后自动关机")
    parser.add_argument("--no-network-recovery", action="store_true", help="禁用自动网络异常恢复")
    parser.add_argument("--no-negative-check", action="store_true", help="禁用自动决斗负样本检测")
    parser.add_argument("--no-auto-char-switch", action="store_true", help="禁用结算满级自动切换角色")
    parser.add_argument("--no-deck-setup", action="store_true", help="跳过启动时为未满级角色默认配置融合挂机卡组")
    parser.add_argument("--no-mission-collect", action="store_true", help="禁用每个阶段结束后自动检查四栏目任务并一键收取")
    parser.add_argument("--setup-decks", action="store_true", help="仅为所有未满级角色在空位配置融合挂机卡组后退出")
    args = parser.parse_args()

    configure_runtime(
        adb=args.adb,
        device=args.device,
        device_explicit=args.device is not None,
        db=args.db,
        auto_network_recovery=not args.no_network_recovery,
        enable_auto_duel_negative_check=not args.no_negative_check,
        auto_character_switch=not args.no_auto_char_switch,
        startup_fusion_deck_setup=False if args.no_deck_setup else None,
        collect_missions=not args.no_mission_collect,
    )

    if args.gui:
        from duel_stages_gui import launch_gui

        return launch_gui()

    if args.once and args.stage is None and not args.loop and not args.setup_decks:
        parser.error("--once requires a stage number or --loop")

    try:
        with runtime_execution_lock():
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

            if args.setup_decks:
                reset_execution_control()
                configure_fusion_decks_for_all_non_max_characters()
                return 0

            if args.loop:
                reset_execution_control()
                try:
                    run_custom_loop(
                        args.loop,
                        rounds=args.rounds,
                        rest_minutes=args.rest,
                        auto_shutdown=args.shutdown,
                    )
                    return 0
                except (StopRequested, KeyboardInterrupt):
                    logger.info("[CustomLoop] 已手动停止")
                    return 1
                except (SystemExit, Exception) as error:
                    logger.error("[CustomLoop] 执行失败：%s", error)
                    return 1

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
    except RuntimeError as error:
        print(f"启动中止：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main() or 0)
