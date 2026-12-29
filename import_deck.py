import argparse
import base64
import collections
import ctypes
import difflib
import html as html_lib
import json
import logging
import os
import re
import struct
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

import numpy as np

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import duel_stages as ds

logger = logging.getLogger("import_deck")

APP_DIR = ds.APP_DIR
BUNDLE_DIR = ds.BUNDLE_DIR
CACHE_FILE = APP_DIR / "ydke_card_cache.json"
OFFLINE_DB_ZIP = (
    APP_DIR / "ygocdb_cards.zip"
    if (APP_DIR / "ygocdb_cards.zip").is_file()
    else BUNDLE_DIR / "ygocdb_cards.zip"
)
SKILL_MAP_FILE = (
    APP_DIR / "skill_name_map.json"
    if (APP_DIR / "skill_name_map.json").is_file()
    else BUNDLE_DIR / "skill_name_map.json"
)
DEFAULT_MUMU_ADB = r"D:\executer\MuMu\MuMuPlayer-12.0\nx_main\adb.exe"

OVERWRITE_ASK = "ask"
OVERWRITE_ALWAYS = "always_overwrite"
OVERWRITE_NEVER = "never_overwrite"
VALID_OVERWRITE_POLICIES = (OVERWRITE_ASK, OVERWRITE_ALWAYS, OVERWRITE_NEVER)

WORLD_ORDER: tuple[str, ...] = (
    "DM",
    "DSOD",
    "GX",
    "5D's",
    "ZEXAL",
    "ARC-V",
    "VRAINS",
    "SEVENS",
    "GO RUSH!!",
)

WORLD_ALIASES: dict[str, str] = {
    "dm": "DM",
    "初代": "DM",
    "游戏王": "DM",
    "dsod": "DSOD",
    "次元之暗面": "DSOD",
    "剧场版": "DSOD",
    "gx": "GX",
    "5ds": "5D's",
    "5d's": "5D's",
    "5d": "5D's",
    "zexal": "ZEXAL",
    "arcv": "ARC-V",
    "arc-v": "ARC-V",
    "vrains": "VRAINS",
    "sevens": "SEVENS",
    "gorush": "GO RUSH!!",
    "gorush!!": "GO RUSH!!",
    "go rush": "GO RUSH!!",
    "go rush!!": "GO RUSH!!",
}

# Built-in character bio/alias profiles so stylized diagonal banners never fail character lookup.
# Any unlisted character still works via banner + bio fallback matching.
CHARACTER_PROFILES: tuple[dict[str, Any], ...] = (
    {
        "name": "暗游戏",
        "world": "DM",
        "aliases": ("暗游戏", "法老王", "亚图姆", "yami yugi"),
        "bio_any": ("寄宿于其体内的王之魂", "另一个人格", "千年积木的灵魂"),
        "bio_exclude": ("将王之灵魂吸收进了体内", "为了选"),
    },
    {
        "name": "武藤游戏",
        "world": "DM",
        "aliases": ("武藤游戏", "表游戏", "yugi muto"),
        "bio_any": ("将王之灵魂吸收进了体内", "完成了千年积木", "为了选"),
        "bio_exclude": ("寄宿于其体内的王之魂",),
    },
    {
        "name": "海马濑人",
        "world": "DM",
        "aliases": ("海马濑人", "海马", "社长", "seto kaiba"),
        "bio_any": ("海马集团", "海马娱乐集团", "史上最伟大的决斗者"),
        "bio_exclude": ("海马濑人的弟弟", "木马", "圭平"),
    },
    {
        "name": "城之内克也",
        "world": "DM",
        "aliases": ("城之内克也", "城之内", "joey wheeler"),
        "bio_any": ("城之内克也", "城之内", "时间魔术师", "真红眼黑龙"),
        "bio_exclude": ("昆虫羽蛾", "恐龙龙崎", "海马集团", "孔雀舞"),
    },
    {
        "name": "孔雀舞",
        "world": "DM",
        "aliases": ("孔雀舞", "mai valentine"),
        "bio_any": ("孔雀舞", "鹰身女郎", "神鹰女郎", "亚马逊"),
        "bio_exclude": (),
    },
    {
        "name": "真崎杏子",
        "world": "DM",
        "aliases": ("真崎杏子", "杏子", "tea gardner"),
        "bio_any": ("真崎杏子，", "今年16岁", "黑魔导女孩贤者的宝石", "舞蹈"),
        "bio_exclude": ("千年积木",),
    },
    {
        "name": "昆虫羽蛾",
        "world": "DM",
        "aliases": ("昆虫羽蛾", "羽蛾", "weevil"),
        "bio_any": ("昆虫羽蛾", "昆虫卡组"),
        "bio_exclude": (),
    },
    {
        "name": "恐龙龙崎",
        "world": "DM",
        "aliases": ("恐龙龙崎", "龙崎", "rex raptor"),
        "bio_any": ("恐龙龙崎", "屈居亚军"),
        "bio_exclude": (),
    },
    {
        "name": "梶木渔太",
        "world": "DM",
        "aliases": ("梶木渔太", "渔太", "mako tsunami"),
        "bio_any": ("梶木渔太", "海卡组", "海洋", "渔夫"),
        "bio_exclude": (),
    },
    {
        "name": "暗貘良",
        "world": "DM",
        "aliases": ("暗貘良", "貘良", "yami bakura"),
        "bio_any": ("暗貘良", "千年智慧轮中的邪灵"),
        "bio_exclude": (),
    },
    {
        "name": "盗贼基斯",
        "world": "DM",
        "aliases": ("盗贼基斯", "基斯", "bandit keith"),
        "bio_any": ("盗贼基斯", "左轮枪龙"),
        "bio_exclude": (),
    },
    {
        "name": "伊西丝·伊修达尔",
        "world": "DM",
        "aliases": ("伊西丝", "伊西丝·伊修达尔", "ishizu"),
        "bio_any": ("伊西丝", "千年首饰", "预知未来"),
        "bio_exclude": ("古鲁斯", "利希德"),
    },
    {
        "name": "利希德",
        "world": "DM",
        "aliases": ("利希德", "odion"),
        "bio_any": ("利希德", "陷阱卡组", "守墓"),
        "bio_exclude": ("古鲁斯", "伊西丝"),
    },
    {
        "name": "帕加索斯",
        "world": "DM",
        "aliases": ("帕加索斯", "帕加索斯·J·克罗佛德", "贝卡斯", "pegasus"),
        "bio_any": ("帕加索斯", "卡通", "千年眼", "国际幻象社"),
        "bio_exclude": (),
    },
    {
        "name": "暗马利克",
        "world": "DM",
        "aliases": ("暗马利克", "yami marik"),
        "bio_any": ("暗马利克", "黑暗人格", "太阳神的翼神龙"),
        "bio_exclude": (),
    },
    {
        "name": "马利克·伊修达尔",
        "world": "DM",
        "aliases": ("马利克", "马利克·伊修达尔", "marik"),
        "bio_any": ("古鲁斯", "GHOULS", "守墓的一族", "马利克"),
        "bio_exclude": ("暗马利克", "黑暗人格"),
    },
    {
        "name": "海马木马",
        "world": "DM",
        "aliases": ("海马木马", "木马", "海马圭平", "mokuba"),
        "bio_any": ("海马木马", "木马", "海马濑人的弟弟", "副社长"),
        "bio_exclude": (),
    },
    {
        "name": "游城十代",
        "world": "GX",
        "aliases": ("游城十代", "十代", "jaden yuki"),
        "bio_any": ("游城十代", "元素英雄", "奥西里斯红"),
        "bio_exclude": ("尤贝尔",),
    },
    {
        "name": "万丈目准",
        "world": "GX",
        "aliases": ("万丈目准", "万丈目", "chazz"),
        "bio_any": ("万丈目", "武装龙", "扰乱"),
        "bio_exclude": (),
    },
    {
        "name": "天上院明日香",
        "world": "GX",
        "aliases": ("天上院明日香", "明日香", "alexis"),
        "bio_any": ("明日香", "电子天使"),
        "bio_exclude": (),
    },
    {
        "name": "丸藤亮",
        "world": "GX",
        "aliases": ("丸藤亮", "凯撒亮", "电子龙", "zane"),
        "bio_any": ("丸藤亮", "电子流", "电子终结龙", "凯撒"),
        "bio_exclude": (),
    },
    {
        "name": "爱德·菲尼克斯",
        "world": "GX",
        "aliases": ("爱德", "爱德·菲尼克斯", "aster"),
        "bio_any": ("爱德", "命运英雄"),
        "bio_exclude": (),
    },
    {
        "name": "尤贝尔",
        "world": "GX",
        "aliases": ("尤贝尔", "yubel"),
        "bio_any": ("尤贝尔",),
        "bio_exclude": (),
    },
    {
        "name": "不动游星",
        "world": "5D's",
        "aliases": ("不动游星", "游星", "yusei"),
        "bio_any": ("不动游星", "星尘龙", "加速同步", "5D's队"),
        "bio_exclude": ("乌鸦", "杰克", "黑翼龙"),
    },
    {
        "name": "杰克·阿特拉斯",
        "world": "5D's",
        "aliases": ("杰克", "杰克·阿特拉斯", "jack atlas"),
        "bio_any": ("杰克·阿特拉斯", "红莲魔龙", "绝对王者"),
        "bio_exclude": ("乌鸦", "黑翼龙"),
    },
    {
        "name": "乌鸦·霍根",
        "world": "5D's",
        "aliases": ("乌鸦", "乌鸦·霍根", "克罗", "crow"),
        "bio_any": ("乌鸦", "黑羽", "黑翼龙"),
        "bio_exclude": (),
    },
    {
        "name": "十六夜秋",
        "world": "5D's",
        "aliases": ("十六夜秋", "秋", "akiza"),
        "bio_any": ("十六夜秋", "黑蔷薇龙", "黑玫瑰龙"),
        "bio_exclude": (),
    },
    {
        "name": "九十九游马",
        "world": "ZEXAL",
        "aliases": ("九十九游马", "游马", "游马与星光体", "yuma"),
        "bio_any": ("九十九游马", "游马", "希望皇霍普", "星光体"),
        "bio_exclude": (),
    },
    {
        "name": "天城快斗",
        "world": "ZEXAL",
        "aliases": ("天城快斗", "快斗", "kite"),
        "bio_any": ("天城快斗", "快斗", "银河眼光子龙"),
        "bio_exclude": (),
    },
    {
        "name": "神代凌牙",
        "world": "ZEXAL",
        "aliases": ("神代凌牙", "鲨鱼", "凌牙", "shark"),
        "bio_any": ("神代凌牙", "鲨鱼"),
        "bio_exclude": (),
    },
    {
        "name": "榊游矢",
        "world": "ARC-V",
        "aliases": ("榊游矢", "游矢", "yuya"),
        "bio_any": ("榊游矢", "异色眼灵摆龙", "娱乐伙伴"),
        "bio_exclude": (),
    },
    {
        "name": "赤马零儿",
        "world": "ARC-V",
        "aliases": ("赤马零儿", "零儿", "declan"),
        "bio_any": ("赤马零儿", "DDD", "异次元"),
        "bio_exclude": (),
    },
    {
        "name": "Playmaker",
        "world": "VRAINS",
        "aliases": ("playmaker", "藤木游作", "游作", "ai", "playmaker和ai"),
        "bio_any": ("Playmaker", "藤木游作", "解码语者", "防火龙", "电子界"),
        "bio_exclude": (),
    },
    {
        "name": "左轮",
        "world": "VRAINS",
        "aliases": ("左轮", "鸿上了见", "varis", "revolver"),
        "bio_any": ("左轮", "鸿上了见", "装弹枪管龙", "枪弹"),
        "bio_exclude": (),
    },
    {
        "name": "Soulburner",
        "world": "VRAINS",
        "aliases": ("soulburner", "穗村尊", "转生炎兽"),
        "bio_any": ("Soulburner", "穗村尊", "转生炎兽"),
        "bio_exclude": (),
    },
)

COMMON_CHARACTER_SUGGESTIONS: tuple[str, ...] = tuple(p["name"] for p in CHARACTER_PROFILES)


def set_windows_clipboard(text: str) -> None:
    """Copy Unicode text to Windows clipboard (auto-synced to MuMu Android clipboard)."""
    u32 = ctypes.windll.user32
    k32 = ctypes.windll.kernel32
    k32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    k32.GlobalAlloc.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [ctypes.c_void_p]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    u32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]

    for _ in range(8):
        if u32.OpenClipboard(0):
            try:
                u32.EmptyClipboard()
                buf = (text + "\0").encode("utf-16-le")
                h = k32.GlobalAlloc(0x0042, len(buf))
                ptr = k32.GlobalLock(h)
                ctypes.memmove(ptr, buf, len(buf))
                k32.GlobalUnlock(h)
                u32.SetClipboardData(13, h)  # CF_UNICODETEXT
                return
            finally:
                u32.CloseClipboard()
        time.sleep(0.1)
    raise RuntimeError("Failed to open Windows clipboard")


OCR_RADICAL_FIXES = (
    ("钅艮", "银"),
    ("氵可", "河"),
    ("目艮", "眼"),
    ("礻申", "神"),
    ("礻巨", "柜"),
    ("马奇", "骑"),
    ("扌由", "抽"),
    ("女那", "娜"),
    ("釒刂", "剑"),
    ("黑犬", "默"),
    ("黑大", "默"),
    ("日才", "时"),
    ("自勹", "的"),
    ("自勺", "的"),
    ("刁、", "小"),
    ("“卜", "小"),
    ("米刂", "术"),
    ("皇殳", "毁"),
    ("廣", "魔"),
    ("度", "魔"),
    ("座", "魔"),
    ("骈", "骑"),
    ("乓", "兵"),
    ("争默", "静默"),
    ("工興", "工具"),
    ("容岩", "熔岩"),
    ("杰", "态"),
    ("币", "师"),
    ("阝可", "阿"),
)


def normalize_card_name(name: str) -> str:
    if not name:
        return ""
    # Fullwidth ASCII -> halfwidth
    out = []
    for ch in name:
        code = ord(ch)
        if 0xFF01 <= code <= 0xFF5E:
            out.append(chr(code - 0xFEE0))
        else:
            out.append(ch)
    s = "".join(out).lower()
    for bad, good in OCR_RADICAL_FIXES:
        s = s.replace(bad, good)
    return re.sub(r"[\s・·\-－—–:：!！?？,，.。/／'\"“”‘’()（）\[\]【】]", "", s)


def decode_ydke(ydke_str: str) -> tuple[list[int], list[int]]:
    s = ydke_str.strip()
    if s.startswith("ydke://"):
        s = s[len("ydke://") :]
    parts = s.split("!")
    def _dec(b64: str) -> list[int]:
        if not b64:
            return []
        raw = base64.b64decode(b64)
        return list(struct.unpack("<" + "I" * (len(raw) // 4), raw))
    main_ids = _dec(parts[0]) if len(parts) > 0 else []
    extra_ids = _dec(parts[1]) if len(parts) > 1 else []
    return main_ids, extra_ids


def parse_ydk(path: Path) -> tuple[list[int], list[int]]:
    main_ids, extra_ids = [], []
    section = None
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line == "#main":
            section = "main"
        elif line == "#extra":
            section = "extra"
        elif line.startswith("!side"):
            section = "side"
        elif line.isdigit():
            if section == "main":
                main_ids.append(int(line))
            elif section == "extra":
                extra_ids.append(int(line))
    return main_ids, extra_ids


def load_skill_map() -> dict[str, list[str]]:
    if SKILL_MAP_FILE.exists():
        try:
            raw = json.loads(SKILL_MAP_FILE.read_text(encoding="utf-8"))
            return {k.lower(): ([v] if isinstance(v, str) else list(v)) for k, v in raw.items()}
        except Exception:
            pass
    return {}


def resolve_skill_keywords(skill_input: str) -> list[str]:
    """Resolve an English or Chinese skill name into ordered Chinese/raw search keywords."""
    if not skill_input:
        return []
    s = skill_input.strip()
    smap = load_skill_map()
    kws = list(smap.get(s.lower(), []))
    if s not in kws:
        kws.append(s)
    return kws


def fetch_dlm_url(url: str) -> tuple[list[dict], str, str]:
    """
    Standalone parser for Duel Links Meta deck URLs (no browser / no AI required).
    Returns (cards_list, skill_en_name, suggested_deck_name).
    """
    req = urllib.request.Request(url.strip(), headers={"User-Agent": "Mozilla/5.0"})
    body = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", errors="replace")

    skill_m = re.search(r'href="/skills/([^"]+)"', body)
    skill_en = html_lib.unescape(urllib.parse.unquote(skill_m.group(1))) if skill_m else ""

    title_m = re.search(r"<title>(.*?)</title>", body, re.S)
    suggested_name = ""
    if title_m:
        t = html_lib.unescape(title_m.group(1)).split("|")[0].strip()
        suggested_name = re.sub(r"\s+Deck\s+from\s+.*$", "", t, flags=re.I).strip()[:16]

    card_hrefs = re.findall(r'<a\s+href="/cards/([^"]+)"\s+class="image-wrapper', body)
    en_names = [html_lib.unescape(urllib.parse.unquote(c)) for c in card_hrefs]
    if not en_names:
        raise RuntimeError(f"未能从 DLM 页面解析到卡表：{url}")

    # Build English name -> card info index from offline ygocdb_cards.zip
    en_index: dict[str, dict] = {}
    if OFFLINE_DB_ZIP.exists():
        with zipfile.ZipFile(OFFLINE_DB_ZIP) as zf:
            raw = json.loads(zf.read("cards.json").decode("utf-8"))
        for item in raw.values():
            en = (item.get("en_name") or "").strip().lower()
            if en and item.get("id"):
                ctype = int((item.get("data") or {}).get("type", 0) or 0)
                is_extra = bool(ctype & (0x40 | 0x2000 | 0x800000 | 0x4000000))
                en_index[en] = {
                    "id": int(item["id"]),
                    "sc": item.get("sc_name", "") or "",
                    "md": item.get("md_name", "") or "",
                    "cn": item.get("cn_name", "") or "",
                    "en": item.get("en_name", "") or "",
                    "section": "extra" if is_extra else "main",
                }

    cards: list[dict] = []
    for en, cnt in collections.Counter(en_names).items():
        info = en_index.get(en.lower())
        if info:
            row = dict(info)
            row["count"] = cnt
            cards.append(row)
        else:
            logger.warning("[DeckImport] 离线库未命中英文卡名，保留原名尝试: %s", en)
            cards.append({"id": 0, "sc": en, "md": "", "cn": "", "en": en, "section": "main", "count": cnt})

    # Order main deck first, then extra deck
    cards.sort(key=lambda c: 0 if c["section"] == "main" else 1)
    return cards, skill_en, suggested_name


def load_cache() -> dict[str, dict]:
    cache: dict[str, dict] = {}
    if OFFLINE_DB_ZIP.exists():
        try:
            with zipfile.ZipFile(OFFLINE_DB_ZIP) as zf:
                raw = json.loads(zf.read("cards.json").decode("utf-8"))
            for item in raw.values():
                cid = item.get("id")
                if not cid:
                    continue
                cache[str(cid)] = {
                    "id": int(cid),
                    "sc": item.get("sc_name", "") or "",
                    "md": item.get("md_name", "") or "",
                    "cn": item.get("cn_name", "") or "",
                    "en": item.get("en_name", "") or "",
                }
        except Exception as exc:
            logger.warning("Failed to load offline db %s: %s", OFFLINE_DB_ZIP, exc)
    if CACHE_FILE.exists():
        try:
            user_cache = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
            for k, v in user_cache.items():
                if k not in cache or not cache[k].get("sc"):
                    cache[k] = v
        except Exception:
            pass
    return cache


def save_cache(cache: dict[str, dict]) -> None:
    CACHE_FILE.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")


def lookup_card_info(card_id: int, cache: dict[str, dict]) -> dict:
    key = str(card_id)
    if key in cache and cache[key].get("sc"):
        return cache[key]
    for attempt in range(5):
        try:
            url = f"https://ygocdb.com/api/v0/?search={card_id}"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            res = data.get("result", [])
            m = next((r for r in res if r.get("id") == card_id), res[0] if res else {})
            info = {
                "id": card_id,
                "sc": m.get("sc_name", "") or "",
                "md": m.get("md_name", "") or "",
                "cn": m.get("cn_name", "") or "",
                "en": m.get("en_name", "") or "",
            }
            if info["sc"] or info["md"] or info["cn"]:
                cache[key] = info
                save_cache(cache)
            return info
        except Exception as exc:
            logger.warning("ygocdb lookup %s attempt %d failed: %s", card_id, attempt + 1, exc)
            time.sleep(0.6 * (attempt + 1))
    return {"id": card_id, "sc": "", "md": "", "cn": "", "en": ""}


def build_search_queries(card: dict) -> list[str]:
    """Generate ordered search queries from most specific to fallback core tokens."""
    queries: list[str] = []
    def _add(q: str):
        q = q.strip()
        if q and q not in queries:
            queries.append(q)

    sc = card.get("sc", "")
    md = card.get("md", "")
    cn = card.get("cn", "")

    _add(sc)
    _add(md)
    # Strip quotes if card name is wrapped in “...” / 「...」
    for src in (sc, md):
        stripped = re.sub(r'[“”"\'「」『』]', "", src).strip()
        if stripped and stripped != src:
            _add(stripped)

    # Split on Konami punctuation / spaces to get clean substring fallbacks
    for src in (sc, md, cn):
        if not src:
            continue
        parts = [p.strip() for p in re.split(r"[・·\-－—–:：\s]+", src) if len(p.strip()) >= 2]
        if len(parts) >= 2:
            # Prefer longer distinctive tokens (skip generic prefixes like 编号90 / S / I)
            for p in sorted(parts, key=len, reverse=True):
                if not re.fullmatch(r"(编号\d+|no\.?\d+|[a-zA-Z]{1,2})", p, re.I):
                    _add(p)
        # Also try removing spaces/punctuation if sc has ascii letters like S：P小夜骑士
        if re.search(r"[：:－・]", src):
            no_prefix = re.sub(r"^[A-Za-z：:·・\s]+", "", src).strip()
            if len(no_prefix) >= 3:
                _add(no_prefix)

    _add(cn)
    return queries


def is_card_title_match(ocr_title: str, card: dict) -> tuple[bool, float]:
    norm_ocr = normalize_card_name(ocr_title)
    if not norm_ocr:
        return False, 0.0
    candidates = [card.get("sc", ""), card.get("md", ""), card.get("cn", "")]
    best_score = 0.0
    for cand in candidates:
        nc = normalize_card_name(cand)
        if not nc:
            continue
        if norm_ocr == nc:
            return True, 1.0
        # Handle slight OCR drop/noise on long names
        ratio = difflib.SequenceMatcher(None, norm_ocr, nc).ratio()
        if ratio > best_score:
            best_score = ratio
    # Long official names often have 1-2 kanji split into radicals by OCR (e.g. 魔->廣, 骑->马奇, 娜->女那)
    max_cand_len = max((len(normalize_card_name(c)) for c in candidates if c), default=0)
    threshold = 0.56 if max_cand_len >= 6 else 0.65
    return best_score >= threshold, best_score


def is_filter_bar_expanded(screen) -> bool:
    """Detect expanded filter panel by the solid white sort dropdown bar at (30, 940, 430, 980)."""
    crop = ds._crop_base_box(screen, 30, 940, 430, 980)
    white_ratio = float(((crop[:, :, 0] > 210) & (crop[:, :, 1] > 210) & (crop[:, :, 2] > 210)).mean())
    return white_ratio >= 0.55


def ensure_filter_bar(expanded: bool) -> object:
    scr = ds.capture_screen()
    cur = is_filter_bar_expanded(scr)
    if cur != expanded:
        ds._tap_base_point(scr, 65, 680, "展开搜索栏" if expanded else "收起搜索栏", log_prefix="DeckImport")
        time.sleep(0.7)
        scr = ds.capture_screen()
    return scr


def ensure_include_unowned(screen) -> object:
    bar_txt = ds._ocr_compact_text(ds._crop_base_box(screen, 100, 640, 710, 725), upscale=1)
    if "未拥有" in bar_txt:
        return screen
    logger.info("[DeckImport] 切换为 显示拥有+未拥有卡片")
    scr = ensure_filter_bar(True)
    ds._tap_base_point(scr, 665, 960, "切换拥有+未拥有", log_prefix="DeckImport")
    time.sleep(0.9)
    return ds.capture_screen()


def is_single_deck_editor(screen) -> bool:
    txt = ds._ocr_compact_text(ds._crop_base_box(screen, 15, 90, 235, 175), upscale=1)
    return "主卡组" in txt or "额外卡组" in txt


def read_deck_counts(screen) -> tuple[int | None, int | None]:
    def _parse(y1: int, y2: int) -> int | None:
        for box, up in (((145, y1, 222, y2), 3), ((15, y1, 235, y2), 1), ((15, y1, 235, y2), 2)):
            txt = ds._ocr_compact_text(ds._crop_base_box(screen, *box), upscale=up)
            nums = re.findall(r"\d+", txt)
            if nums:
                return int(nums[-1])
        return None
    return _parse(92, 132), _parse(130, 172)


def clear_deck_if_needed() -> None:
    scr = ds.capture_screen()
    main_cnt, extra_cnt = read_deck_counts(scr)
    if (main_cnt or 0) == 0 and (extra_cnt or 0) == 0:
        logger.info("[DeckImport] 当前卡组已为空")
        return
    logger.info("[DeckImport] 清空当前卡组 (主=%s, 额外=%s)", main_cnt, extra_cnt)
    ds._tap_base_point(scr, 52, 275, "点击清空卡组垃圾桶", log_prefix="DeckImport")
    time.sleep(1.0)
    scr2 = ds.capture_screen()
    # Confirm modal ("好" / "是" on right blue button or center)
    lines = ds._ocr_crop_lines(ds._crop_base_box(scr2, 100, 620, 620, 920), upscale=2)
    clicked = False
    for txt, cx, cy in lines:
        norm = txt.replace(" ", "")
        if norm in ("是", "好", "确认", "确定", "删除"):
            ds._tap_base_point(scr2, 100 + int(cx * 720 / scr2.width), 620 + int(cy * 1280 / scr2.height), f"确认清空({norm})", log_prefix="DeckImport")
            clicked = True
            break
    if not clicked:
        ds._tap_base_point(scr2, 500, 790, "确认清空(默认右侧键)", log_prefix="DeckImport")
    time.sleep(1.0)


def is_ime_bar_open(screen) -> bool:
    """True only when Android's white bottom IME input bar is visible (checks right-side 确定 area untouched by toasts)."""
    crop = ds._crop_base_box(screen, 565, 1195, 710, 1265)
    white_ratio = float(((crop[:, :, 0] > 230) & (crop[:, :, 1] > 230) & (crop[:, :, 2] > 230)).mean())
    return white_ratio >= 0.70


def confirm_ime_bar_if_open(label: str = "确定IME输入") -> bool:
    """Safely tap 确定 (640, 1228) ONLY when the white IME bar is confirmed open."""
    for _ in range(8):
        cur = ds.capture_screen()
        if is_ime_bar_open(cur):
            ds._tap_base_point(cur, 640, 1228, label, log_prefix="DeckImport")
            time.sleep(0.5)
            return True
        time.sleep(0.25)
    return False


def _find_search_modal_geometry(screen) -> tuple[int, int]:
    """Dynamically locate (input_y, btn_y) inside the 文字搜索 modal for 0..N rows of search history."""
    arr = np.asarray(screen.convert("RGB").resize((720, 1280)))

    # 1. Input box: white horizontal bar in y=360..660 (use right side x=420..620 to avoid black text on left)
    box_region = arr[360:660, 420:620]
    white_in = ((box_region[:, :, 0] > 230) & (box_region[:, :, 1] > 230) & (box_region[:, :, 2] > 230)).mean(axis=1)
    input_y = 495
    in_run = False
    start = 0
    for idx, flag in enumerate(white_in >= 0.70):
        if flag and not in_run:
            start = idx
            in_run = True
        elif not flag and in_run:
            if 28 <= (idx - start) <= 85:
                input_y = 360 + (start + idx) // 2
                break
            in_run = False

    # 2. Modal footer: pure white left margin (x=70..185) beside the centered blue 搜索/关闭 button in y=640..980
    footer_left = arr[640:980, 70:185]
    white_ft = ((footer_left[:, :, 0] > 230) & (footer_left[:, :, 1] > 230) & (footer_left[:, :, 2] > 230)).mean(axis=1)
    ys = np.where(white_ft >= 0.70)[0]
    if len(ys) >= 40:
        btn_y = 640 + int((ys[0] + ys[-1]) // 2)
    else:
        band = ds._find_centered_blue_button_band(screen, 650, 960)
        btn_y = (band[0] + band[1]) // 2 if band else 817
    return input_y, btn_y


def search_keyword(query: str) -> object:
    scr = ensure_filter_bar(True)
    set_windows_clipboard(query)
    # Tap 文字搜索 (auto-opens modal + IME bar)
    ds._tap_base_point(scr, 535, 875, f"文字搜索:{query}", log_prefix="DeckImport")
    time.sleep(0.5)
    # Dismiss auto-opened IME bar ONLY if white IME bar actually appeared
    confirm_ime_bar_if_open("收起初始IME")
    modal_scr = ds.capture_screen()
    input_y, btn_y = _find_search_modal_geometry(modal_scr)
    # Tap modal trash at (612, btn_y) to clear any previous text
    ds._tap_base_point(modal_scr, 612, btn_y, f"清空旧搜索词(y={btn_y})", log_prefix="DeckImport")
    time.sleep(0.45)
    # Re-focus input box at (360, input_y) and wait for white IME bar
    ds._tap_base_point(modal_scr, 360, input_y, f"聚焦搜索框(y={input_y})", log_prefix="DeckImport")
    ime_ready = False
    for _ in range(10):
        time.sleep(0.25)
        if is_ime_bar_open(ds.capture_screen()):
            ime_ready = True
            break
    if not ime_ready:
        logger.warning("[DeckImport] 聚焦搜索框后未弹出IME输入栏，重试点击输入框")
        ds._tap_base_point(modal_scr, 360, input_y, f"重试聚焦搜索框(y={input_y})", log_prefix="DeckImport")
        time.sleep(0.6)
    set_windows_clipboard(query)
    time.sleep(0.3)
    ds.run_adb("shell", "input", "keyevent", "279")
    time.sleep(0.45)
    # Confirm IME input ONLY if white IME bar is open
    confirm_ime_bar_if_open("确定IME输入")
    # Re-read modal geometry (button y may have shifted slightly if history changed) and tap '搜索'
    modal_scr2 = ds.capture_screen()
    _, btn_y2 = _find_search_modal_geometry(modal_scr2)
    ds._tap_base_point(modal_scr2, 360, btn_y2, f"执行搜索(y={btn_y2})", log_prefix="DeckImport")
    time.sleep(0.9)
    # Collapse filter bar to inspect full result grid
    return ensure_filter_bar(False)


def has_card_at_cell(screen, col_index: int) -> bool:
    """Check if card grid row 1, column `col_index` (0..5) contains a card using spatial std (not cross-channel std)."""
    x1 = 20 + col_index * 114
    x2 = min(715, x1 + 98)
    cell = ds._crop_base_box(screen, x1, 755, x2, 910)
    spatial_std = float(cell.std(axis=(0, 1)).mean())
    return spatial_std >= 18.0


def has_first_search_result(screen) -> bool:
    return has_card_at_cell(screen, 0)


def ocr_detail_card_title(screen) -> str:
    crop = ds._crop_base_box(screen, 70, 260, 585, 342)
    return ds._ocr_compact_text(crop, upscale=2)


def is_card_detail_view(screen) -> bool:
    # Top bar has 如何获得 / 卡组列表 buttons
    txt = ds._ocr_compact_text(ds._crop_base_box(screen, 30, 165, 380, 225), upscale=1)
    return "如何获得" in txt or "卡组列表" in txt


def add_single_card(card: dict) -> bool:
    queries = build_search_queries(card)
    count = int(card["count"])
    display = card.get("sc") or card.get("md") or card.get("en") or str(card["id"])

    for query in queries:
        ds.check_execution_control()
        logger.info("[DeckImport] 搜索 [%s] x%d (关键词: %s)", display, count, query)
        grid_scr = search_keyword(query)
        if not has_first_search_result(grid_scr):
            logger.info("[DeckImport] 关键词 [%s] 无结果，尝试下一备选", query)
            continue

        is_single_result = not has_card_at_cell(grid_scr, 1)
        is_exact_official_query = query in (card.get("sc", ""), card.get("md", "")) and len(query) >= 3

        # Open first card detail
        ds._tap_base_point(grid_scr, 72, 825, "打开首张结果详情", log_prefix="DeckImport")
        time.sleep(0.8)

        detail_scr = ds.capture_screen()
        if not is_card_detail_view(detail_scr):
            time.sleep(0.6)
            detail_scr = ds.capture_screen()
        if not is_card_detail_view(detail_scr):
            logger.warning("[DeckImport] 未能进入卡片详情页")
            continue

        prev_title = None
        same_title_hits = 0
        matched = False

        for step in range(18):
            if not is_card_detail_view(detail_scr):
                break
            # Check if '>' right arrow actually exists at (685..718, 670..750)
            arrow_crop = ds._crop_base_box(detail_scr, 685, 670, 718, 750)
            arrow_white = float(((arrow_crop[:, :, 0] > 210) & (arrow_crop[:, :, 1] > 210) & (arrow_crop[:, :, 2] > 210)).mean())
            has_next_arrow = arrow_white >= 0.004

            title = ocr_detail_card_title(detail_scr)
            ok, score = is_card_title_match(title, card)
            if not ok and step == 0 and is_single_result and not has_next_arrow and is_exact_official_query:
                logger.info(
                    "[DeckImport]   详情 #1: 精准官方全名仅返回唯一结果，自动认定命中 (OCR=%r, score=%.2f)",
                    title,
                    score,
                )
                ok = True
            else:
                logger.info("[DeckImport]   详情 #%d: OCR=%r (match=%s, score=%.2f)", step + 1, title, ok, score)

            if ok:
                # Section sanity check: if adding a Main Deck card accidentally increments Extra Deck (or vice versa), undo it!
                before_m, before_e = read_deck_counts(detail_scr)
                ds._tap_base_point(detail_scr, 88, 515, f"添加 {display} (1/{count})", log_prefix="DeckImport")
                time.sleep(0.55)
                chk_scr = ds.capture_screen()
                chk_m, chk_e = read_deck_counts(chk_scr)
                wrong_section = (
                    (card.get("section") == "main" and before_e is not None and chk_e is not None and chk_e > before_e)
                    or (card.get("section") == "extra" and before_m is not None and chk_m is not None and chk_m > before_m)
                )
                if wrong_section:
                    logger.warning(
                        "[DeckImport]   检测到加入错误卡组区 (期望=%s, 主:%s->%s, 额外:%s->%s)，立即移除并继续查找",
                        card.get("section"),
                        before_m,
                        chk_m,
                        before_e,
                        chk_e,
                    )
                    ds._tap_base_point(chk_scr, 88, 795, "撤销误加卡片(移除)", log_prefix="DeckImport")
                    time.sleep(0.5)
                    detail_scr = ds.capture_screen()
                else:
                    for i in range(1, count):
                        ds._tap_base_point(chk_scr, 88, 515, f"添加 {display} ({i+1}/{count})", log_prefix="DeckImport")
                        time.sleep(0.5)
                    after_scr = ds.capture_screen()
                    after_m, after_e = read_deck_counts(after_scr)
                    logger.info(
                        "[DeckImport] 已添加 [%s] x%d (主:%s->%s, 额外:%s->%s)",
                        display,
                        count,
                        before_m,
                        after_m,
                        before_e,
                        after_e,
                    )
                    ds._tap_base_point(after_scr, 80, 1230, "返回卡组编辑主界面", log_prefix="DeckImport")
                    time.sleep(0.7)
                    return True

            if is_single_result and not has_next_arrow:
                break
            if title and title == prev_title:
                same_title_hits += 1
                if same_title_hits >= 1:
                    break
            else:
                same_title_hits = 0
                prev_title = title
            # Step to next card using '>' arrow at (696, 710)
            ds._tap_base_point(detail_scr, 696, 710, "查看下一张结果", log_prefix="DeckImport")
            time.sleep(0.55)
            detail_scr = ds.capture_screen()

        # Not matched in this query; return to deck editor if still in card detail
        if is_card_detail_view(detail_scr):
            ds._tap_base_point(detail_scr, 80, 1230, "返回重搜", log_prefix="DeckImport")
            time.sleep(0.7)

    logger.error("[DeckImport] 未能找到并添加卡片: %s (%s)", display, card.get("en", ""))
    return False


def rename_deck(new_name: str) -> None:
    if not new_name:
        return
    scr = ds.capture_screen()
    logger.info("[DeckImport] 重命名卡组为: %s", new_name)
    ds._tap_base_point(scr, 38, 70, "点击卡组重命名", log_prefix="DeckImport")
    time.sleep(0.8)
    # Clear existing text with backspace bursts or trash button; check if IME bar appeared
    scr2 = ds.capture_screen()
    # Select all & delete or send DEL several times
    for _ in range(12):
        ds.run_adb("shell", "input", "keyevent", "67")
    set_windows_clipboard(new_name)
    time.sleep(0.25)
    ds.run_adb("shell", "input", "keyevent", "279")
    time.sleep(0.35)
    confirm_ime_bar_if_open("确认卡组名称IME")
    time.sleep(0.6)


def select_skill_by_keyword(skill_input: str) -> bool:
    keywords = resolve_skill_keywords(skill_input)
    if not keywords:
        return False
    norm_kws = [normalize_card_name(k) for k in keywords if normalize_card_name(k)]
    scr = ds.capture_screen()
    logger.info("[DeckImport] 尝试设置技能: %s (匹配词: %s)", skill_input, keywords)
    ds._tap_base_point(scr, 460, 130, "打开技能列表", log_prefix="DeckImport")
    time.sleep(1.2)

    seen: list[str] = []
    for page in range(25):
        ds.check_execution_control()
        cur = ds.capture_screen()
        # Only inspect fully visible rows inside the scroll viewport (y=325..1140) so clipped header items are never misclicked
        lines = ds._ocr_crop_lines(ds._crop_base_box(cur, 80, 325, 660, 1140), upscale=1)
        txts = [t.replace(" ", "") for t, _, _ in lines]
        for txt, cx, cy in lines:
            norm_txt = normalize_card_name(txt)
            if not norm_txt:
                continue
            matched = False
            for nk in norm_kws:
                if nk in norm_txt or (len(nk) >= 4 and difflib.SequenceMatcher(None, nk, norm_txt).ratio() >= 0.72):
                    matched = True
                    break
            if matched:
                tap_y = 325 + int(cy * 1280 / cur.height)
                logger.info("[DeckImport] 第 %d 页命中技能: %s (y=%d)", page + 1, txt, tap_y)
                ds._tap_base_point(cur, 360, tap_y, f"选择技能:{txt}", log_prefix="DeckImport")
                time.sleep(1.1)
                cur2 = ds.capture_screen()
                if is_single_deck_editor(cur2):
                    return True
                btn_lines = ds._ocr_crop_lines(ds._crop_base_box(cur2, 160, 680, 660, 1185), upscale=1)
                for t2, cx2, cy2 in btn_lines:
                    t2c = t2.replace(" ", "")
                    if any(k in t2c for k in ("设置", "决定", "好", "确认", "确定", "装备")):
                        ds._tap_base_point(
                            cur2,
                            160 + int(cx2 * 720 / cur2.width),
                            680 + int(cy2 * 1280 / cur2.height),
                            f"确认技能({t2c})",
                            log_prefix="DeckImport",
                        )
                        time.sleep(1.1)
                        break
                if not is_single_deck_editor(ds.capture_screen()):
                    ds._tap_base_point(ds.capture_screen(), 80, 1230, "返回卡组编辑器", log_prefix="DeckImport")
                    time.sleep(1.8)
                return True
        if txts == seen:
            break
        seen = txts
        # Controlled shorter swipe (880 -> 360) with 0.9s settle so no row gets skipped or clipped at top
        ds._swipe_base_points(cur, 360, 880, 360, 360, duration_ms=480, label="下翻技能列表", log_prefix="DeckImport")
        time.sleep(0.9)

    logger.warning("[DeckImport] 当前角色未找到已解锁的技能 [%s]（可能尚未在卡片商人/角色升级中解锁），返回卡组编辑器", skill_input)
    ds._tap_base_point(ds.capture_screen(), 80, 1230, "返回卡组编辑器", log_prefix="DeckImport")
    time.sleep(0.8)
    return False


def save_deck() -> None:
    scr = ds.capture_screen()
    logger.info("[DeckImport] 点击保存卡组")
    ds._tap_base_point(scr, 240, 1230, "保存卡组", log_prefix="DeckImport")
    time.sleep(1.5)
    for _ in range(3):
        scr2 = ds.capture_screen()
        # Check "保存卡组？" confirmation dialog (right blue button '保存' around 510, 760)
        modal_txt = ds._ocr_compact_text(ds._crop_base_box(scr2, 120, 500, 600, 840), upscale=1)
        if "更改使用的角色" in modal_txt:
            ds._tap_base_point(scr2, 210, 700, "保持当前角色(取消切换)", log_prefix="DeckImport")
            time.sleep(1.0)
            continue
        if "保存卡组" in modal_txt or "尚未拥有" in modal_txt or "无法用于决斗" in modal_txt:
            lines = ds._ocr_crop_lines(ds._crop_base_box(scr2, 360, 680, 660, 850), upscale=1)
            clicked = False
            for txt, cx, cy in lines:
                if "保存" in txt.replace(" ", ""):
                    ds._tap_base_point(scr2, 360 + int(cx * 720 / scr2.width), 680 + int(cy * 1280 / scr2.height), "确认保存卡组(右蓝键)", log_prefix="DeckImport")
                    clicked = True
                    break
            if not clicked:
                ds._tap_base_point(scr2, 510, 760, "确认保存卡组(默认右蓝键)", log_prefix="DeckImport")
            time.sleep(1.5)
            continue
        if ds._dismiss_unexpected_close_modal(scr2):
            time.sleep(1.0)
            continue
        lines = ds._ocr_crop_lines(ds._crop_base_box(scr2, 160, 700, 560, 960), upscale=2)
        dismissed = False
        for txt, cx, cy in lines:
            if txt.replace(" ", "") in ("好", "确定", "确认", "关闭", "是"):
                ds._tap_base_point(scr2, 160 + int(cx * 720 / scr2.width), 700 + int(cy * 1280 / scr2.height), f"确认保存({txt})", log_prefix="DeckImport")
                time.sleep(1.0)
                dismissed = True
                break
        if not dismissed:
            break


def normalize_world_name(world: str) -> str:
    w = (world or "").strip()
    if not w or w in ("自动", "auto", "Auto", "AUTO", "全系列"):
        return ""
    if w in ("当前人物", "当前角色", "current"):
        return "CURRENT"
    key = w.lower().replace(" ", "")
    for alias, canonical in WORLD_ALIASES.items():
        if key == alias.replace(" ", ""):
            return canonical
    for canonical in WORLD_ORDER:
        if w.upper() == canonical.upper():
            return canonical
    return w


def resolve_character_profile(character_name: str, world_hint: str = "") -> dict[str, Any] | None:
    target = normalize_card_name(character_name)
    if not target:
        return None
    norm_world = normalize_world_name(world_hint)
    candidates: list[dict[str, Any]] = []
    for prof in CHARACTER_PROFILES:
        for alias in prof["aliases"]:
            if normalize_card_name(alias) == target:
                candidates.append(prof)
                break
    if not candidates:
        for prof in CHARACTER_PROFILES:
            for alias in prof["aliases"]:
                na = normalize_card_name(alias)
                if len(target) >= 2 and (target in na or na in target):
                    candidates.append(prof)
                    break
    if not candidates:
        return None
    if norm_world and norm_world not in ("", "CURRENT"):
        for c in candidates:
            if c["world"].upper() == norm_world.upper():
                return c
    return candidates[0]


def read_character_bio_text(screen) -> str:
    return ds._ocr_compact_text(ds._crop_base_box(screen, 10, 440, 430, 740), upscale=1)


def matches_character_screen(
    screen,
    character_name: str,
    profile: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """
    Check whether the currently displayed Character Screen matches `character_name`.
    Combines stylized banner OCR + crisp horizontal Chinese bio OCR + profile exclusion guards.
    Returns (matched, debug_summary).
    """
    banner = ds._read_character_name_text(screen)
    bio = read_character_bio_text(screen)
    norm_target = normalize_card_name(character_name)
    norm_banner = normalize_card_name(banner)
    norm_bio = normalize_card_name(bio)

    if profile is not None:
        # Exclusion guard prevents false matches (e.g. 暗游戏 bio mentions 武藤游戏, 海马木马 mentions 海马濑人).
        for ex in profile.get("bio_exclude", ()):
            nex = normalize_card_name(ex)
            if nex and nex in norm_bio:
                return False, f"banner={banner!r} excluded_by={ex!r}"

        # Exact banner match on any profile alias
        for alias in profile.get("aliases", ()):
            na = normalize_card_name(alias)
            if na and norm_banner and (na == norm_banner or (len(na) >= 2 and na in norm_banner)):
                return True, f"banner={banner!r}"

        # Bio anchor match
        for anchor in profile.get("bio_any", ()):
            na = normalize_card_name(anchor)
            if na and na in norm_bio:
                return True, f"bio_anchor={anchor!r}"

        return False, f"banner={banner!r} bio={bio[:28]!r}"

    # Generic fallback for any character not in CHARACTER_PROFILES
    if norm_target and norm_banner:
        if norm_target == norm_banner or (len(norm_target) >= 2 and norm_target in norm_banner):
            return True, f"banner={banner!r}"
        if len(norm_target) >= 3 and difflib.SequenceMatcher(None, norm_target, norm_banner).ratio() >= 0.72:
            return True, f"banner_fuzzy={banner!r}"

    if norm_target and norm_bio and norm_target in norm_bio:
        pos = norm_bio.find(norm_target)
        cnt = norm_bio.count(norm_target)
        # Prefer subject mentions (near start of bio or repeated >= 2 times)
        if pos <= 40 or cnt >= 2 or len(norm_target) >= 3:
            return True, f"bio_match(pos={pos},cnt={cnt})"

    return False, f"banner={banner!r} bio={bio[:28]!r}"


def read_current_deck_name(screen) -> str:
    for up in (2, 1):
        txt = ds._ocr_compact_text(ds._crop_base_box(screen, 55, 42, 560, 96), upscale=up).strip()
        if txt:
            return txt
    return ""


def inspect_current_deck_slot(screen=None, fallback_name: str = "") -> dict[str, Any]:
    """
    Inspect the currently open Single Deck Editor slot without modifying anything.
    Returns {'occupied': bool, 'deck_name': str, 'main_count': int, 'extra_count': int}.
    """
    scr = screen or ds.capture_screen()
    main_cnt, extra_cnt = read_deck_counts(scr)
    if main_cnt is None and extra_cnt is None:
        ds.interruptible_sleep(0.5)
        scr = ds.capture_screen()
        main_cnt, extra_cnt = read_deck_counts(scr)

    deck_name = read_current_deck_name(scr) or (fallback_name or "").strip()
    # Secondary visual check on real card slot #1 inside the upper deck grid (y=305..455, below toolbar)
    slot1_cell = ds._crop_base_box(scr, 28, 305, 118, 455)
    has_card_art = float(slot1_cell.std(axis=(0, 1)).mean()) >= 22.0
    m = main_cnt or 0
    e = extra_cnt or 0
    occupied = bool(m > 0 or e > 0 or has_card_art)
    return {
        "occupied": occupied,
        "deck_name": deck_name or "卡组",
        "main_count": m,
        "extra_count": e,
        "has_card_art": has_card_art,
    }


def _collect_all_world_picker_rows(stop_at_world: str = "") -> list[dict[str, Any]]:
    """
    Open 更换系列 (World Picker) on Character Screen and enumerate worlds in fixed top-to-bottom order
    (DM, DSOD, GX, 5D's, ZEXAL, ARC-V, VRAINS, SEVENS, GO RUSH!!).
    When `stop_at_world` is given, stops scrolling as soon as that world is found.
    """
    import cv2

    screen = ds.capture_screen()
    if not ds._is_world_picker_open(screen):
        ds._tap_base_point(screen, 135, 75, "打开世界选择(更换系列)", log_prefix="DeckImport")
        for _ in range(8):
            ds.check_execution_control()
            ds.interruptible_sleep(0.7)
            cur = ds.capture_screen()
            if ds._is_world_picker_open(cur):
                screen = cur
                break
    if not ds._is_world_picker_open(screen):
        raise RuntimeError("未能打开角色界面的「更换系列」世界选择面板")

    # Scroll cleanly to top first
    for _ in range(3):
        ds.check_execution_control()
        prev_body = np.asarray(screen.convert("RGB").resize((720, 1280)))[665:1145, 175:495]
        ds._swipe_base_points(screen, 360, 720, 360, 1080, duration_ms=350, label="滚回世界列表顶部", log_prefix="DeckImport")
        ds.interruptible_sleep(0.6)
        nxt = ds.capture_screen()
        nxt_body = np.asarray(nxt.convert("RGB").resize((720, 1280)))[665:1145, 175:495]
        screen = nxt
        if float(np.abs(nxt_body.astype(int) - prev_body.astype(int)).mean()) < 1.5:
            break

    ordered: list[dict[str, Any]] = []
    seen_grays: list[Any] = []
    stop_upper = (stop_at_world or "").strip().upper()
    for scroll_steps in range(6):
        ds.check_execution_control()
        cur_rows = ds._enumerate_visible_world_picker_rows(screen)
        for row in cur_rows:
            l_gray = cv2.cvtColor(row["logo_patch"], cv2.COLOR_RGB2GRAY)
            if any(ds._match_world_logo_patches(l_gray, sp) for sp in seen_grays):
                continue
            seen_grays.append(l_gray)
            idx = len(ordered)
            world_name = WORLD_ORDER[idx] if idx < len(WORLD_ORDER) else f"WORLD_{idx + 1}"
            ordered.append(
                {
                    "world_name": world_name,
                    "scroll_steps": scroll_steps,
                    "y_center": row["y_center"],
                    "is_current": row["is_current"],
                    "is_unlocked": row["is_unlocked"],
                    "ocr_name": row["ocr_name"],
                }
            )
        if stop_upper and any(w["world_name"].upper() == stop_upper for w in ordered):
            break
        prev_body = np.asarray(screen.convert("RGB").resize((720, 1280)))[665:1145, 175:495]
        ds._swipe_base_points(screen, 360, 1020, 360, 720, duration_ms=380, label="向下滚动世界列表", log_prefix="DeckImport")
        ds.interruptible_sleep(0.75)
        nxt = ds.capture_screen()
        nxt_body = np.asarray(nxt.convert("RGB").resize((720, 1280)))[665:1145, 175:495]
        screen = nxt
        if float(np.abs(nxt_body.astype(int) - prev_body.astype(int)).mean()) < 1.5:
            break

    return ordered


def select_world_on_character_screen(target_world: str) -> bool:
    """Switch to `target_world` (e.g. 'DM', 'GX', '5D\'s') while on Character Screen."""
    norm = normalize_world_name(target_world)
    if not norm or norm == "CURRENT":
        return True

    logger.info("[DeckImport] 切换角色界面至目标世界：%s", norm)
    ds.set_state_machine(f"DECK_IMPORT -> 切换世界: {norm}")
    worlds = _collect_all_world_picker_rows(stop_at_world=norm)
    match = next((w for w in worlds if w["world_name"].upper() == norm.upper()), None)
    if match is None:
        # Close picker cleanly
        ds._tap_base_point(ds.capture_screen(), 60, 1225, "关闭世界选择", log_prefix="DeckImport")
        ds.interruptible_sleep(0.8)
        raise RuntimeError(f"未在世界列表中找到世界 [{norm}]")
    if not match["is_unlocked"]:
        ds._tap_base_point(ds.capture_screen(), 60, 1225, "关闭世界选择", log_prefix="DeckImport")
        ds.interruptible_sleep(0.8)
        raise RuntimeError(f"目标世界 [{norm}] 尚未解锁")
    if match["is_current"]:
        logger.info("[DeckImport] 当前已处于目标世界 [%s]，关闭世界选择面板", norm)
        ds._tap_base_point(ds.capture_screen(), 60, 1225, "保持当前世界", log_prefix="DeckImport")
        ds.interruptible_sleep(0.8)
        return True

    return ds._select_world_target_from_char_screen(match)


def select_character_on_character_screen(character_name: str, world: str = "") -> str:
    """
    Locate and select `character_name` on Character Screen.
    If `world` is specified (or inferred from CHARACTER_PROFILES), switches to that world first.
    Returns matched character display name.
    """
    profile = resolve_character_profile(character_name, world)
    norm_world = normalize_world_name(world)
    if not norm_world and profile is not None:
        norm_world = profile["world"]

    # First check if already on Character Screen and already viewing target character (when world isn't forced different)
    cur = ds.capture_screen()
    if not ds._is_character_screen(cur):
        if not ds._return_to_main_page_cleanly():
            raise RuntimeError("无法返回游戏主界面，请检查模拟器状态")
        if not ds._open_character_screen_from_main():
            raise RuntimeError("未能从主界面打开角色界面")
        cur = ds.capture_screen()

    if not norm_world:
        ok_now, dbg = matches_character_screen(cur, character_name, profile)
        if ok_now:
            logger.info("[DeckImport] 当前人物已命中 [%s] (%s)", character_name, dbg)
            return profile["name"] if profile else character_name

    if norm_world and norm_world != "CURRENT":
        if not select_world_on_character_screen(norm_world):
            raise RuntimeError(f"切换至世界 [{norm_world}] 失败")
        cur = ds.capture_screen()

    def _scan_current_world() -> str | None:
        seen_patches: list[Any] = []
        carousel_slots = (255, 395, 535, 665)
        scr = ds.capture_screen()
        for swipe_idx in range(16):
            ds.check_execution_control()
            scr = ds.capture_screen()
            if not ds._is_character_screen(scr):
                break
            candidates: list[int | None] = [None]
            arr_bottom = np.asarray(scr.convert("RGB").resize((720, 1280)))[1155:1245]
            for sx in carousel_slots:
                if arr_bottom[:, max(140, sx - 35) : min(715, sx + 35)].std() > 25.0:
                    candidates.append(sx)

            new_in_window = False
            for tap_x in candidates:
                ds.check_execution_control()
                if tap_x is not None:
                    ds._tap_base_point(scr, tap_x, 1200, f"查看角色槽({tap_x})", log_prefix="DeckImport")
                    ds.interruptible_sleep(0.7)
                    scr = ds.capture_screen()
                    if not ds._is_character_screen(scr):
                        continue

                patch = ds._get_character_banner_patch(scr)
                if ds._is_seen_patch(patch, seen_patches):
                    continue
                seen_patches.append(patch)
                new_in_window = True

                ok, dbg = matches_character_screen(scr, character_name, profile)
                logger.info("[DeckImport] 检查角色 #%d: %s -> match=%s", len(seen_patches), dbg, ok)
                if ok:
                    return profile["name"] if profile else character_name

            if not new_in_window and swipe_idx > 0:
                break

            prev_strip = np.asarray(scr.convert("RGB").resize((720, 1280)))[1155:1250, 150:705]
            ds._swipe_base_points(scr, 595, 1200, 180, 1200, duration_ms=420, label="滚动角色列表", log_prefix="DeckImport")
            ds.interruptible_sleep(0.75)
            nxt = ds.capture_screen()
            nxt_strip = np.asarray(nxt.convert("RGB").resize((720, 1280)))[1155:1250, 150:705]
            if float(np.abs(nxt_strip.astype(int) - prev_strip.astype(int)).mean()) < 2.0:
                break
        return None

    ds.set_state_machine(f"DECK_IMPORT -> 查找人物: {character_name}")
    found = _scan_current_world()
    if found:
        logger.info("[DeckImport] 已定位到目标人物：%s", found)
        return found

    # If world was auto and not found in initial world, search remaining unlocked Speed Duel worlds
    if not norm_world:
        worlds = _collect_all_world_picker_rows()
        ds._tap_base_point(ds.capture_screen(), 60, 1225, "关闭世界选择", log_prefix="DeckImport")
        ds.interruptible_sleep(0.7)
        for w in worlds:
            if w["is_current"] or not w["is_unlocked"]:
                continue
            ds.check_execution_control()
            logger.info("[DeckImport] 当前世界未找到 [%s]，尝试在世界 [%s] 查找", character_name, w["world_name"])
            if ds._select_world_target_from_char_screen(w):
                found = _scan_current_world()
                if found:
                    logger.info("[DeckImport] 已在世界 [%s] 定位到目标人物：%s", w["world_name"], found)
                    return found

    raise RuntimeError(f"未能找到目标人物 [{character_name}]（请确认人物已解锁、名称拼写正确或手动指定所属世界）")


def _find_visible_row0_cyan_slots(screen, ry: int) -> list[int]:
    """Detect visible unlocked deck slot x-centers along Row 0 (y=ry) for horizontal scrolling (slot >= 5)."""
    arr = np.asarray(screen.convert("RGB").resize((720, 1280)))
    strip = arr[ry + 65 : min(1280, ry + 105), 185:715]
    cyan = ((strip[:, :, 2] > 170) & (strip[:, :, 1] > 140) & (strip[:, :, 0] < 70)).mean(axis=0)
    xs = np.where(cyan >= 0.05)[0]
    clusters: list[list[int]] = []
    for x in xs:
        gx = 185 + int(x)
        if not clusters or gx - clusters[-1][-1] > 28:
            clusters.append([gx])
        else:
            clusters[-1].append(gx)
    centers: list[int] = []
    for cl in clusters:
        if len(cl) >= 6:
            # Cyan deck-box icon sits ~34px left of the card center
            card_xc = min(695, int((cl[0] + cl[-1]) // 2) + 34)
            centers.append(card_xc)
    return centers


def open_character_deck_slot(slot_index: int, char_label: str = "当前人物") -> dict[str, Any]:
    """
    Called while on Character Screen for the target character.
    Opens 卡组编辑器 (where the selected character is guaranteed to be Row 0),
    opens the 1-based `slot_index` deck slot, and waits for Single Deck Editor.
    Returns slot preview metadata from the Deck Editor list.
    """
    if slot_index < 1 or slot_index > 15:
        raise ValueError(f"卡组槽位号必须为 1~15，当前收到：{slot_index}")

    ds.set_state_machine(f"DECK_IMPORT -> 打开 {char_label} 第 {slot_index} 个卡组")
    cs = ds.capture_screen()
    ds._tap_base_point(cs, 290, 68, f"打开[{char_label}]卡组编辑器", log_prefix="DeckImport")

    editor_scr = None
    for _ in range(15):
        ds.check_execution_control()
        ds.interruptible_sleep(0.75)
        cur = ds.capture_screen()
        if ds._is_deck_editor_screen(cur) and len(ds._find_deck_editor_rows(cur, y_max=1140)) >= 1:
            editor_scr = cur
            break
    if editor_scr is None:
        raise RuntimeError("未能打开卡组编辑器")

    rows = ds._find_deck_editor_rows(editor_scr, y_max=1140)
    target_row = rows[0]
    ry = target_row["y_top"]
    yc = ry + 70
    arr_720 = np.asarray(editor_scr.convert("RGB").resize((720, 1280)))

    if slot_index <= 4:
        slot = target_row["slots"][slot_index - 1]
        if slot["kind"] == "none":
            unlocked_cnt = sum(1 for s in target_row["slots"] if s["kind"] != "none")
            raise RuntimeError(
                f"人物 [{char_label}] 的第 {slot_index} 个卡组槽位尚未解锁（当前可见已解锁槽位数：{unlocked_cnt}）"
            )
        list_label = ds._inspect_slot_label(arr_720, ry, slot["xc"])
        tap_x = slot["xc"]
        list_kind = slot["kind"]
    else:
        if target_row["slots"][3]["kind"] == "none":
            unlocked_cnt = sum(1 for s in target_row["slots"] if s["kind"] != "none")
            raise RuntimeError(
                f"人物 [{char_label}] 的第 {slot_index} 个卡组槽位尚未解锁（当前仅解锁 {unlocked_cnt} 个槽位）"
            )
        extra_steps = slot_index - 4
        for step_i in range(extra_steps):
            ds.check_execution_control()
            ds._swipe_base_points(
                editor_scr,
                560,
                yc,
                424,
                yc,
                duration_ms=420,
                label=f"横向右移卡组槽位({step_i + 1}/{extra_steps})",
                log_prefix="DeckImport",
            )
            ds.interruptible_sleep(0.65)
            editor_scr = ds.capture_screen()

        # Re-read Row 0 after horizontal scroll and pick the rightmost unlocked slot
        rows_after = ds._find_deck_editor_rows(editor_scr, y_max=1140)
        if not rows_after:
            raise RuntimeError("横向滑动卡组槽位后未能识别人物行")
        ry = rows_after[0]["y_top"]
        yc = ry + 70
        centers = _find_visible_row0_cyan_slots(editor_scr, ry)
        if not centers:
            raise RuntimeError(f"人物 [{char_label}] 的第 {slot_index} 个卡组槽位尚未解锁或超出范围")
        tap_x = centers[-1]
        arr_after = np.asarray(editor_scr.convert("RGB").resize((720, 1280)))
        list_label = ds._inspect_slot_label(arr_after, ry, tap_x)
        list_kind = "scrolled_slot"

    logger.info(
        "[DeckImport] 进入人物 [%s] 第 %d 个卡组槽位 (x=%d, y=%d, 列表标签=%r, 类型=%s)",
        char_label,
        slot_index,
        tap_x,
        yc,
        list_label,
        list_kind,
    )
    ds._tap_base_point(editor_scr, tap_x, yc, f"打开第{slot_index}个卡组", log_prefix="DeckImport")

    for _ in range(15):
        ds.check_execution_control()
        ds.interruptible_sleep(0.7)
        cur = ds.capture_screen()
        if is_single_deck_editor(cur):
            return {"list_label": list_label, "list_kind": list_kind}
    raise RuntimeError(f"点击第 {slot_index} 个卡组槽位后未能进入单卡组编辑界面")


def navigate_to_character_deck_slot(
    world: str,
    character: str,
    slot_index: int,
) -> tuple[str, dict[str, Any]]:
    """
    Navigate from anywhere in Duel Links to the target character's 1-based `slot_index` Single Deck Editor.
    - If `character` is empty (or `world == 'CURRENT'`): uses the current active character on Character Screen.
    - Otherwise switches to the specified world (or inferred world) and locates `character`.
    Returns (resolved_character_label, slot_meta).
    """
    norm_world = normalize_world_name(world)
    char_clean = (character or "").strip()

    cur = ds.capture_screen()
    if not ds._is_character_screen(cur):
        if not ds._return_to_main_page_cleanly():
            raise RuntimeError("无法返回游戏主界面，请确认决斗链接处于可操作状态")
        if not ds._open_character_screen_from_main():
            raise RuntimeError("未能打开角色界面")

    if not char_clean or norm_world == "CURRENT":
        cs = ds.capture_screen()
        cur_name = ds._read_character_name_text(cs)
        label = cur_name if cur_name and cur_name != "未知角色" else "当前人物"
        logger.info("[DeckImport] 使用当前人物 [%s]，准备打开第 %d 个卡组", label, slot_index)
        meta = open_character_deck_slot(slot_index, label)
        return label, meta

    resolved_name = select_character_on_character_screen(char_clean, norm_world)
    meta = open_character_deck_slot(slot_index, resolved_name)
    return resolved_name, meta


def load_deck_source(
    *,
    source: str = "",
    url: str = "",
    ydke: str = "",
    ydk: str = "",
    json_path: str = "",
) -> tuple[list[dict], str, str]:
    """
    Unified deck source loader supporting DLM URL, ydke:// string, .ydk file, or .json file.
    Returns (cards, auto_skill, auto_name).
    """
    src = (source or "").strip()
    if src and not any((url, ydke, ydk, json_path)):
        low = src.lower()
        if low.startswith(("http://", "https://")):
            url = src
        elif low.startswith("ydke://"):
            ydke = src
        elif low.endswith(".ydk"):
            ydk = src
        elif low.endswith(".json"):
            json_path = src
        elif "!" in src and len(src) >= 16 and not os.path.exists(src):
            # Raw YDKE payload without ydke:// prefix
            ydke = "ydke://" + src
        elif os.path.isfile(src):
            ydk = src
        else:
            raise ValueError(f"无法识别的卡组来源格式：{src}\n请输入 Duel Links Meta 网址、ydke:// 字符串或 .ydk 文件路径。")

    cards: list[dict] = []
    auto_skill = ""
    auto_name = ""

    if url:
        cards, auto_skill, auto_name = fetch_dlm_url(url)
        logger.info("[DeckImport] 从 URL 解析成功：技能=%r，建议名=%r", auto_skill, auto_name)
        return cards, auto_skill, auto_name

    if json_path:
        data = json.loads(Path(json_path).read_text(encoding="utf-8"))
        for sec in ("main", "extra"):
            for item in data.get(sec, []):
                row = dict(item)
                row["section"] = sec
                cards.append(row)
        return cards, auto_skill, auto_name

    if ydke:
        main_ids, extra_ids = decode_ydke(ydke)
    elif ydk:
        main_ids, extra_ids = parse_ydk(Path(ydk))
    else:
        raise ValueError("请提供卡组来源（DLM 网页链接、ydke:// 字符串、.ydk 或 .json 文件）")

    cache = load_cache()
    for sec, ids in (("main", main_ids), ("extra", extra_ids)):
        for cid, cnt in collections.Counter(ids).items():
            info = dict(lookup_card_info(cid, cache))
            info["count"] = cnt
            info["section"] = sec
            cards.append(info)
    return cards, auto_skill, auto_name


def run_deck_import(
    *,
    source: str = "",
    url: str = "",
    ydke: str = "",
    ydk: str = "",
    json_path: str = "",
    use_current_editor: bool = False,
    world: str = "",
    character: str = "",
    slot_index: int = 1,
    deck_name: str = "",
    skill: str = "",
    import_skill: bool = True,
    save: bool = True,
    overwrite_policy: str = OVERWRITE_ASK,
    on_occupied: Callable[[dict[str, Any]], str] | None = None,
) -> dict[str, Any]:
    """
    Programmatic entry point used by both GUI and CLI.
    Handles source parsing, optional character/slot navigation, slot occupancy detection,
    overwrite policy enforcement ('ask' / 'always_overwrite' / 'never_overwrite'),
    card search & preset addition, skill equipping, renaming, and saving.
    """
    if overwrite_policy not in VALID_OVERWRITE_POLICIES:
        raise ValueError(f"无效的覆盖策略：{overwrite_policy}，可选：{VALID_OVERWRITE_POLICIES}")

    t0 = time.monotonic()
    ds.update_runtime_state(
        run_state="running",
        mode_text="卡组导入 (DLM / YDKE)",
        stage_label="解析卡表来源...",
        round_current=1,
        round_total=1,
        step_current=0,
        step_total=1,
        state_machine="DECK_IMPORT -> 解析卡组来源",
    )

    cards, auto_skill, auto_name = load_deck_source(
        source=source,
        url=url,
        ydke=ydke,
        ydk=ydk,
        json_path=json_path,
    )
    target_skill = (skill.strip() or auto_skill) if import_skill else ""
    target_name = deck_name.strip() or auto_name
    total_cards = sum(int(c["count"]) for c in cards)
    logger.info(
        "[DeckImport] 已解析 %d 种卡片（总计 %d 张）| 目标名称=%r | 目标技能=%r | 覆盖策略=%s",
        len(cards),
        total_cards,
        target_name or "(不重命名)",
        target_skill or "(不导入技能)",
        overwrite_policy,
    )

    resolved_char = "当前卡组编辑页"
    slot_meta: dict[str, Any] = {}
    if use_current_editor:
        scr = ds.capture_screen()
        if not is_single_deck_editor(scr):
            raise RuntimeError("当前不在单个卡组编辑界面（未检测到主卡组/额外卡组），请先进入目标卡组编辑页或改用「指定人物与槽位」模式！")
    else:
        resolved_char, slot_meta = navigate_to_character_deck_slot(world, character, int(slot_index))

    target_desc = (
        "当前已打开卡组"
        if use_current_editor
        else f"{resolved_char} · 第 {slot_index} 个卡组"
    )
    ds.update_runtime_state(
        stage_label=target_desc,
        step_current=0,
        step_total=len(cards),
        state_machine=f"DECK_IMPORT -> 检测槽位占用: {target_desc}",
    )

    # Occupancy check before any destructive action
    slot_info = inspect_current_deck_slot(fallback_name=str(slot_meta.get("list_label") or ""))
    effective_policy = overwrite_policy
    occupied_info: dict[str, Any] | None = None

    if slot_info["occupied"]:
        occupied_info = {
            "world": normalize_world_name(world) or "自动",
            "character": resolved_char,
            "slot_index": int(slot_index),
            "use_current_editor": bool(use_current_editor),
            "existing_name": slot_info["deck_name"],
            "main_count": slot_info["main_count"],
            "extra_count": slot_info["extra_count"],
            "new_name": target_name or "新卡组",
        }
        logger.warning(
            "[DeckImport] 检测到目标槽位 [%s] 已有卡组：%r（主卡组 %d 张，额外卡组 %d 张）",
            target_desc,
            slot_info["deck_name"],
            slot_info["main_count"],
            slot_info["extra_count"],
        )

        decision = "skip"
        if overwrite_policy == OVERWRITE_ALWAYS:
            logger.info("[DeckImport] 覆盖策略为【始终覆盖】，将清空原卡组并覆盖导入")
            decision = "overwrite"
        elif overwrite_policy == OVERWRITE_NEVER:
            logger.info("[DeckImport] 覆盖策略为【始终不覆盖】，已跳过导入并保留原卡组")
            decision = "skip"
        else:
            ds.set_state_machine(f"DECK_IMPORT -> 等待用户确认是否覆盖 ({slot_info['deck_name']})")
            if on_occupied is not None:
                decision = (on_occupied(occupied_info) or "skip").strip()
            elif sys.stdin and sys.stdin.isatty():
                ans = input(
                    f"\n目标槽位 [{target_desc}] 已有卡组「{slot_info['deck_name']}」"
                    f"（主{slot_info['main_count']}/额{slot_info['extra_count']}）。\n"
                    "是否清空并覆盖？[y=覆盖本次 / a=始终覆盖 / n=跳过取消 / s=始终不覆盖] (默认 n): "
                ).strip().lower()
                if ans == "y":
                    decision = "overwrite"
                elif ans == "a":
                    decision = OVERWRITE_ALWAYS
                elif ans == "s":
                    decision = OVERWRITE_NEVER
                else:
                    decision = "skip"
            else:
                logger.warning("[DeckImport] 非交互模式下遇到已占用卡组且策略为【每次询问】，默认安全跳过")
                decision = "skip"

        if decision == OVERWRITE_ALWAYS:
            effective_policy = OVERWRITE_ALWAYS
            should_overwrite = True
        elif decision == "overwrite":
            should_overwrite = True
        elif decision == OVERWRITE_NEVER:
            effective_policy = OVERWRITE_NEVER
            should_overwrite = False
        else:
            should_overwrite = False

        if not should_overwrite:
            elapsed = time.monotonic() - t0
            logger.info("[DeckImport] 已取消覆盖，目标卡组保持原样未修改（耗时 %.1fs）", elapsed)
            ds.update_runtime_state(
                run_state="idle",
                state_machine=f"SKIPPED -> 槽位已占用，已保留原卡组 ({slot_info['deck_name']})",
            )
            return {
                "status": "skipped_occupied",
                "world": normalize_world_name(world),
                "character": resolved_char,
                "slot_index": int(slot_index),
                "deck_name": target_name,
                "skill": target_skill,
                "skill_ok": False,
                "total_unique": len(cards),
                "total_cards": total_cards,
                "succeeded": 0,
                "failed": [],
                "final_main": slot_info["main_count"],
                "final_extra": slot_info["extra_count"],
                "elapsed": elapsed,
                "occupied_info": occupied_info,
                "effective_policy": effective_policy,
            }

        ds.set_state_machine(f"DECK_IMPORT -> 清空原卡组 ({slot_info['deck_name']})")
        clear_deck_if_needed()
    else:
        logger.info("[DeckImport] 目标槽位 [%s] 为空卡组，直接开始导入", target_desc)

    scr = ds.capture_screen()
    ensure_include_unowned(scr)

    succeeded: list[dict] = []
    failed: list[dict] = []
    for idx, card in enumerate(cards, 1):
        ds.check_execution_control()
        if not is_single_deck_editor(ds.capture_screen()):
            raise RuntimeError(f"第 {idx} 张卡前检测到已离开卡组编辑界面，中止导入避免误点！")
        display = card.get("sc") or card.get("md") or card.get("en")
        ds.update_runtime_state(
            step_current=idx,
            step_total=len(cards),
            state_machine=f"DECK_IMPORT -> [{idx}/{len(cards)}] {display} x{card['count']}",
        )
        logger.info("[DeckImport] === [%d/%d] %s (%s) x%d ===", idx, len(cards), display, card["section"], card["count"])
        if add_single_card(card):
            succeeded.append(card)
        else:
            failed.append(card)

    skill_ok = False
    if target_skill:
        ds.check_execution_control()
        ds.set_state_machine(f"DECK_IMPORT -> 装备技能: {target_skill}")
        skill_ok = select_skill_by_keyword(target_skill)

    if target_name:
        ds.check_execution_control()
        ds.set_state_machine(f"DECK_IMPORT -> 重命名卡组: {target_name}")
        rename_deck(target_name)

    if save:
        ds.check_execution_control()
        ds.set_state_machine("DECK_IMPORT -> 保存卡组")
        save_deck()

    elapsed = time.monotonic() - t0
    final_scr = ds.capture_screen()
    final_m, final_e = read_deck_counts(final_scr)
    status = "ok" if not failed else "partial"
    logger.info(
        "[DeckImport] 完成！目标=%s | 耗时 %.1fs | 成功 %d/%d 种，失败 %d 种 | 技能(%s)=%s | 当前主卡组=%s，额外卡组=%s",
        target_desc,
        elapsed,
        len(succeeded),
        len(cards),
        len(failed),
        target_skill or "无",
        "已装备" if skill_ok else ("未设置" if not target_skill else "未解锁/未命中"),
        final_m,
        final_e,
    )
    if failed:
        logger.warning("[DeckImport] 未能添加的卡片：")
        for c in failed:
            logger.warning("[DeckImport]   - %s | %s (x%d)", c.get("sc"), c.get("en"), c["count"])

    ds.update_runtime_state(
        run_state="idle",
        state_machine=f"COMPLETED -> 导入完成 ({len(succeeded)}/{len(cards)} 种, 主{final_m}/额{final_e})",
    )
    return {
        "status": status,
        "world": normalize_world_name(world),
        "character": resolved_char,
        "slot_index": int(slot_index),
        "deck_name": target_name,
        "skill": target_skill,
        "skill_ok": skill_ok,
        "total_unique": len(cards),
        "total_cards": total_cards,
        "succeeded": len(succeeded),
        "failed": failed,
        "final_main": final_m,
        "final_extra": final_e,
        "elapsed": elapsed,
        "occupied_info": occupied_info,
        "effective_policy": effective_policy,
    }


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )
    parser = argparse.ArgumentParser(description="通用 Duel Links 卡组导入器（支持 DLM 网页链接 / YDKE / YDK / JSON，缺卡自动预设 + 技能导入）")
    parser.add_argument("--source", default="", help="统一卡组来源（自动识别 DLM URL / ydke:// / .ydk / .json）")
    parser.add_argument("--url", default="", help="Duel Links Meta 卡组页面 URL（脱离 AI/浏览器直接解析卡表与技能）")
    parser.add_argument("--ydke", default="", help="ydke://... 字符串（可直接从 Duel Links Meta 复制）")
    parser.add_argument("--ydk", default="", help=".ydk 文件路径")
    parser.add_argument("--json", default="", help="预解析的卡表 JSON 路径")
    parser.add_argument("--world", default="", help="目标世界（DM/DSOD/GX/5D's/ZEXAL/ARC-V/VRAINS/SEVENS/GO RUSH!!，留空自动）")
    parser.add_argument("--character", default="", help="目标人物名称（如 孔雀舞 / 城之内克也 / 武藤游戏；留空使用当前人物）")
    parser.add_argument("--slot", type=int, default=1, help="目标人物的第几个卡组槽位（1-based，默认 1）")
    parser.add_argument("--current-editor", action="store_true", help="直接导入到当前已打开的单卡组编辑页（不执行人物与槽位跳转）")
    parser.add_argument(
        "--overwrite",
        choices=VALID_OVERWRITE_POLICIES,
        default=OVERWRITE_ASK,
        help="检测到槽位已有卡组时的策略：ask(询问) / always_overwrite(始终覆盖) / never_overwrite(始终不覆盖)",
    )
    parser.add_argument("--name", default="", help="保存时重命名卡组（使用 --url 且留空时默认取卡组英文名）")
    parser.add_argument("--skill", default="", help="技能名称或关键词（中英文均可；使用 --url 且留空时自动提取网页技能）")
    parser.add_argument("--no-skill", action="store_true", help="禁用自动技能导入")
    parser.add_argument("--clear", action="store_true", help="等同于 --overwrite always_overwrite（向后兼容）")
    parser.add_argument("--save", action="store_true", help="导入完成后点击保存")
    parser.add_argument("--adb", default=DEFAULT_MUMU_ADB if os.path.exists(DEFAULT_MUMU_ADB) else "adb")
    parser.add_argument("--device", default="127.0.0.1:16384")
    args = parser.parse_args()

    if not any((args.source, args.url, args.ydke, args.ydk, args.json)):
        parser.error("请提供 --source、--url、--ydke、--ydk 或 --json 参数")

    ds.configure_runtime(adb=args.adb, device=args.device, device_explicit=bool(args.device))
    policy = OVERWRITE_ALWAYS if args.clear else args.overwrite
    # Backward compatibility: if neither --character nor --world nor --slot explicitly targeting navigation and --current-editor not set,
    # keep CLI easy to use: if user passed --character or --world or --slot > 1, navigate; otherwise use_current_editor=True when already in single editor.
    use_current = bool(args.current_editor)
    if not use_current and not args.character and not args.world and args.slot == 1:
        if is_single_deck_editor(ds.capture_screen()):
            use_current = True

    run_deck_import(
        source=args.source,
        url=args.url,
        ydke=args.ydke,
        ydk=args.ydk,
        json_path=args.json,
        use_current_editor=use_current,
        world=args.world,
        character=args.character,
        slot_index=args.slot,
        deck_name=args.name,
        skill=args.skill,
        import_skill=not args.no_skill,
        save=args.save,
        overwrite_policy=policy,
    )


if __name__ == "__main__":
    main()
