# ==========================================
# МХБ & COMEX ӨДРИЙН АРИЛЖААНЫ ТОЙМ - TELEGRAM BOT (НЭГТГЭСЭН БҮРЭН ЭХ КОД)
# - Багц & AON арилжааны тикер код
# - 2 эх сурвалжтай COMEX (comex.mse.mn Laravel Session + mse.mn comexAuction fallback)
# - COMEX худалдагчийн нэр/хаяг ялгах засвар (_apply_comex_kv)
# - Бодит арилжааны огноо (resolve_trade_date) & MAX_LATE_HOURS шөнө дундын засвар
# - Auto Next-Action (404/410 fast fallback)
# - Telegram Retry (ConnectionResetError 104 / 429 / 5xx) + Markdown Fallback
# ==========================================

import os
import re
import io
import sys
import time
import json
import urllib3
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import squarify
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup
from urllib.parse import urljoin

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ==========================================
# 1. ТОХИРГОО
# ==========================================

BOT_TOKEN = (os.getenv("BOT_TOKEN") or "").strip()
CHANNEL = (os.getenv("CHANNEL") or "@openburry").strip()
FORCE_RUN = (os.getenv("FORCE_RUN") or "").strip().lower() in ("1", "true", "yes")

UB_TZ = ZoneInfo("Asia/Ulaanbaatar")

plt.rcParams["font.family"] = "DejaVu Sans"

MSE_BASE_URL = "https://mse.mn"
MSE_URL = "https://mse.mn/todays-trade"
MSE_TRADE_URL = "https://mse.mn/trade"
MSE_SETTINGS_URL = "https://mse.mn/api/public/settings"
MSE_SESSION_TOKEN_URL = "https://mse.mn/api/auth/session-token"
COMEX_BASE_URL = "https://comex.mse.mn"
COMEX_LIST_URL = "https://comex.mse.mn/show_trading_infos"

DEFAULT_NEXT_ACTION = (
    os.getenv("MSE_NEXT_ACTION") or "7f36f424c992d36a7cf052c5c4f5797966438d893e"
).strip()

NEXT_ROUTER_STATE_TREE = (
    "%5B%22%22%2C%7B%22children%22%3A%5B%22(navbar)%22%2C%7B%22children%22%3A%5B"
    "%22(trade)%22%2C%7B%22children%22%3A%5B%22todays-trade%22%2C%7B%22children%22%3A%5B"
    "%22__PAGE__%22%2C%7B%7D%2Cnull%2Cnull%5D%7D%2Cnull%2Cnull%5D%7D%2Cnull%2Cnull%5D%7D"
    "%2Cnull%2Cnull%5D%7D%2Cnull%2Cnull%2Ctrue%5D"
)

MSE_TRADE_ROUTER_STATE_TREE = (
    "%5B%22%22%2C%7B%22children%22%3A%5B%22(navbar)%22%2C%7B%22children%22%3A%5B"
    "%22(coalTrade)%22%2C%7B%22children%22%3A%5B%22trade%22%2C%7B%22children%22%3A%5B"
    "%22__PAGE__%22%2C%7B%7D%2Cnull%2Cnull%5D%7D%2Cnull%2Cnull%5D%7D%2Cnull%2Cnull%5D%7D"
    "%2Cnull%2Cnull%5D%7D%2Cnull%2Cnull%2Ctrue%5D"
)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/157.0.0.0 Safari/537.36"
)

SEC_CH_UA = '"Not-A.Brand";v="99", "Google Chrome";v="157", "Chromium";v="157"'

BROWSER_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,mn;q=0.8",
    "User-Agent": USER_AGENT,
}

COMEX_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/jxl,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
    "Accept-Language": "en-US,en;q=0.9,mn;q=0.8",
    "Cache-Control": "max-age=0",
    "Connection": "keep-alive",
    "DNT": "1",
    "Referer": COMEX_LIST_URL,
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "same-origin",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
    "User-Agent": USER_AGENT,
    "sec-ch-ua": SEC_CH_UA,
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
}

def build_action_headers(next_action, router_state_tree=NEXT_ROUTER_STATE_TREE, referer=MSE_URL):
    return {
        "Accept": "text/x-component",
        "Accept-Language": "en-US,en;q=0.9,mn;q=0.8",
        "Connection": "keep-alive",
        "Content-Type": "text/plain;charset=UTF-8",
        "DNT": "1",
        "Origin": "https://mse.mn",
        "Referer": referer,
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "User-Agent": USER_AGENT,
        "next-action": next_action,
        "next-router-state-tree": router_state_tree,
        "sec-ch-ua": SEC_CH_UA,
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
    }

# ==========================================
# 2. MSE DATA & COUNT ENDPOINTS
# ==========================================

DATA_ENDPOINTS = [
    ("tradingStatus1", "Хувьцаат компанийн I ангилал", "MNT"),
    ("tradingStatus2", "Хувьцаат компанийн II ангилал", "MNT"),
    ("tradingStatus3", "Хувьцаат компанийн III ангилал", "MNT"),
    ("tradingXoc", "Хөрөнгө оруулалтын сан", "MNT"),
    ("tradingAbs", "Хөрөнгөөр баталгаажсан үнэт цаас", "MNT"),
    ("tradingStatusZG", "ЗГҮЦ хоёрдогч зах зээлийн арилжаа", "MNT"),
    ("tradingStatusXK", "Компанийн бондын хоёрдогч зах зээлийн арилжаа", "MNT"),
    ("tradingStatusUSD", "Компанийн бондын хоёрдогч зах зээл USD", "USD"),
    ("tradingBlock", "Багцын арилжаа", "MNT"),
    ("tradingBlockUSD", "Багцын арилжаа USD", "USD"),
    ("tradingAON", "AON арилжаа", "MNT"),
]

COUNT_ENDPOINTS = [
    ("tradingStatus1Count", "Хувьцаат компанийн I ангилал"),
    ("tradingStatus2Count", "Хувьцаат компанийн II ангилал"),
    ("tradingStatus3Count", "Хувьцаат компанийн III ангилал"),
    ("tradingXocCount", "Хөрөнгө оруулалтын сан"),
    ("tradingAbsCount", "Хөрөнгөөр баталгаажсан үнэт цаас"),
    ("tradingStatusZGCount", "ЗГҮЦ хоёрдогч зах зээлийн арилжаа"),
    ("tradingStatusXKCount", "Компанийн бондын хоёрдогч зах зээл"),
    ("tradingStatusUSDCount", "Компанийн бондын хоёрдогч зах зээл USD"),
    ("tradingBlockCount", "Багцын арилжаа"),
    ("tradingBlockUSDCount", "Багцын арилжаа USD"),
]

# ==========================================
# 3. ТООН УТГА ЦЭВЭРЛЭХ & RSC PARSER
# ==========================================

def to_number(value):
    if value is None:
        return 0.0
    if isinstance(value, (int, float, np.number)):
        return float(value)
    text = str(value).strip()
    if not text:
        return 0.0
    text = text.replace(",", "").replace(" ", "").replace("₮", "").replace("$", "")
    try:
        return float(text)
    except Exception:
        return 0.0

def extract_first_number(value):
    """'121.00 USD', '1,265.50 CNY' зэрэг валюттай текстээс эхний тоог гаргана."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, np.number)):
        return float(value)
    s = str(value).strip()
    if not s or s in ("-", "—", "nan", "None"):
        return None
    m = re.search(r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?|[-+]?\d*\.\d+", s)
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None

def fix_encoding(text):
    if not text:
        return ""
    try:
        return str(text).encode("latin1").decode("utf-8").strip()
    except Exception:
        return str(text).strip()

def extract_item_ymd(val):
    """Огнооны текстээс (ISO UTC эсвэл YYYY-MM-DD) УБ цагаар YYYY-MM-DD ялгана."""
    if not val:
        return ""
    s = str(val).strip()
    if "T" in s and (s.endswith("Z") or re.search(r"[+-]\d{2}:?\d{2}$", s)):
        ts = pd.to_datetime(s, errors="coerce", utc=True)
        if pd.notna(ts):
            return ts.tz_convert(UB_TZ).strftime("%Y-%m-%d")
    m = re.search(r"\b(20\d{2})[-./](\d{1,2})[-./](\d{1,2})\b", s)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).strftime("%Y-%m-%d")
        except ValueError:
            return ""
    return ""

def parse_lot_tons(val):
    """'10 багц / 64,000' эсвэл '64,000 тонн' хэлбэрээс тонныг алдахгүй салгана."""
    if not val:
        return 0.0
    s = str(val).strip()
    m_lot = re.search(r"[\d,\.]+\s*(?:багц|lot)?\s*/\s*([\d,\.]+)", s, re.IGNORECASE)
    if m_lot:
        return to_number(m_lot.group(1))
    m_ton = re.search(r"([\d,\.]+)\s*тонн", s, re.IGNORECASE)
    if m_ton:
        return to_number(m_ton.group(1))
    num = extract_first_number(s)
    return num if num is not None else 0.0

def parse_rsc_response(response_text):
    for line in response_text.splitlines():
        line = line.strip()
        if not line.startswith("1:"):
            continue
        json_part = line[2:].strip()
        try:
            return json.loads(json_part)
        except json.JSONDecodeError:
            try:
                decoder = json.JSONDecoder()
                obj, _ = decoder.raw_decode(json_part)
                return obj
            except Exception:
                pass
    return None

def parse_comex_auction_rsc(response_text):
    """comexAuction RSC хариунаас data жагсаалтыг ялгаж авна."""
    for line in response_text.splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        _, _, body = line.partition(":")
        body = body.strip()
        if not body or not body.startswith("{"):
            continue
        try:
            parsed = json.loads(body)
            if isinstance(parsed, dict) and isinstance(parsed.get("data"), list):
                return parsed["data"]
        except Exception:
            try:
                obj, _ = json.JSONDecoder().raw_decode(body)
                if isinstance(obj, dict) and isinstance(obj.get("data"), list):
                    return obj["data"]
            except Exception:
                continue
    return None

def call_mse_endpoint(
    session,
    endpoint,
    next_action,
    parameter="?lang=mn",
    target_url=MSE_URL,
    router_state_tree=NEXT_ROUTER_STATE_TREE,
):
    payload = json.dumps([
        {
            "url": endpoint,
            "parameter": parameter,
            "config": {"hasToken": False}
        }
    ])
    response = session.post(
        target_url,
        headers=build_action_headers(next_action, router_state_tree=router_state_tree, referer=target_url),
        data=payload,
        verify=False,
        timeout=30
    )
    if response.status_code != 200:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")
    parsed = parse_rsc_response(response.text)
    return response, parsed

# ==========================================
# 4. SESSION TOKEN & NEXT-ACTION АВТОМАТ ТОХИРУУЛГА
# ==========================================

def create_clean_mse_session():
    """Хуучирсан/өөр IP-тай mseSessionToken шахахгүйгээр цэвэр сесс үүсгэнэ."""
    session = requests.Session()
    env_token = (os.getenv("MSE_SESSION_TOKEN") or "").strip()
    if env_token:
        session.cookies.set("mseSessionToken", env_token, domain="mse.mn")
    return session

def create_comex_session():
    """Retry хамгаалалттай COMEX сесс үүсгэнэ."""
    session = requests.Session()
    session.headers.update(COMEX_HEADERS)
    retry = Retry(
        total=3,
        backoff_factor=1.0,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session

def refresh_mse_session_token(session):
    """
    /api/public/settings болон /api/auth/session-token дуудаж
    тухайн runner-ийн IP дээр хүчинтэй шинэ mseSessionToken авна.
    """
    api_headers = {
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9,mn;q=0.8",
        "Connection": "keep-alive",
        "DNT": "1",
        "Origin": "https://mse.mn",
        "Referer": "https://mse.mn/todays-trade",
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "User-Agent": USER_AGENT,
        "sec-ch-ua": SEC_CH_UA,
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
    }

    try:
        session.get(MSE_SETTINGS_URL, headers=api_headers, verify=False, timeout=15)
    except Exception as e:
        print(f"   ⚠️ Settings дуудахад алдаа: {e}")

    try:
        post_headers = dict(api_headers)
        post_headers["Content-Type"] = "application/json"

        r = session.post(MSE_SESSION_TOKEN_URL, headers=post_headers, data="", verify=False, timeout=15)
        print(f"🔑 Session-Token API статус: {r.status_code}")

        if r.status_code == 200 and r.text.strip().startswith("{"):
            try:
                data = r.json()
                token = (
                    data.get("mseSessionToken")
                    or data.get("token")
                    or data.get("sessionToken")
                    or (data.get("data") if isinstance(data.get("data"), str) else None)
                )
                if token and isinstance(token, str):
                    session.cookies.set("mseSessionToken", token, domain="mse.mn")
            except Exception:
                pass

        active_token = session.cookies.get("mseSessionToken")
        if active_token:
            print(f"   ✅ Идэвхтэй mseSessionToken: {active_token[:28]}...")
    except Exception as e:
        print(f"   ⚠️ Session-Token авахад алдаа: {e}")

def extract_chunks_from_webpack(webpack_js_text):
    chunk_urls = set()
    for m in re.findall(r'static/chunks/[^"\'\s\\]+\.js', webpack_js_text):
        chunk_urls.add(f"{MSE_BASE_URL}/_next/{m}")

    hash_pairs = re.findall(r'(?:"([^"]+)"|(\d+))\s*:\s*"([0-9a-f]{16})"', webpack_js_text)
    prefix_pairs = re.findall(r'(?:"([^"]+)"|(\d+))\s*:\s*"([^"]+)"', webpack_js_text)

    prefix_map = {}
    for k_str, k_num, val in prefix_pairs:
        key = k_str or k_num
        if not re.fullmatch(r"[0-9a-f]{16}", val) and len(val) < 120:
            prefix_map[key] = val

    for k_str, k_num, h in hash_pairs:
        key = k_str or k_num
        name = prefix_map.get(key, key)
        chunk_urls.add(f"{MSE_BASE_URL}/_next/static/chunks/{name}-{h}.js")
        chunk_urls.add(f"{MSE_BASE_URL}/_next/static/chunks/{name}.{h}.js")

    return chunk_urls

def discover_candidate_actions(session):
    """Хэрэв Next-Action солигдвол JS chunk-уудаас 40-44 урттай шинэ хэшийг автоматаар хайх."""
    print("🔎 MSE сайтаас шинэ Next-Action хэш кодыг хайж байна...")
    chunk_urls = set()
    webpack_urls = set()

    probe_requests = [
        (MSE_URL, {"RSC": "1", "next-router-state-tree": NEXT_ROUTER_STATE_TREE, "User-Agent": USER_AGENT}),
        (MSE_TRADE_URL, {"RSC": "1", "next-router-state-tree": MSE_TRADE_ROUTER_STATE_TREE, "User-Agent": USER_AGENT}),
        (MSE_BASE_URL, {"RSC": "1", "next-router-prefetch": "1", "next-url": "/todays-trade", "User-Agent": USER_AGENT}),
        (MSE_URL, BROWSER_HEADERS),
        (MSE_TRADE_URL, BROWSER_HEADERS),
        (MSE_BASE_URL, BROWSER_HEADERS),
    ]

    for url, hdrs in probe_requests:
        try:
            r = session.get(url, headers=hdrs, verify=False, timeout=15)
            for m in re.findall(r'(?:_next/)?static/chunks/[^"\'\s<>\\]+\.js', r.text):
                clean_m = m if m.startswith("_next/") else f"_next/{m}"
                full_url = f"{MSE_BASE_URL}/{clean_m}"
                if "webpack-" in full_url:
                    webpack_urls.add(full_url)
                else:
                    chunk_urls.add(full_url)
        except Exception:
            pass

    for wp_url in webpack_urls:
        try:
            r = session.get(wp_url, headers=BROWSER_HEADERS, verify=False, timeout=15)
            if r.status_code == 200:
                chunk_urls.update(extract_chunks_from_webpack(r.text))
        except Exception:
            pass

    priority_hashes = []
    other_hashes = []

    for c_url in sorted(chunk_urls):
        if any(skip in c_url for skip in ["polyfills-", "framework-"]):
            continue
        try:
            r = session.get(c_url, headers=BROWSER_HEADERS, verify=False, timeout=10)
            if r.status_code != 200:
                continue
            js = r.text

            for h in re.findall(r'createServerReference\)\("([0-9a-f]{40,44})"', js):
                if h not in priority_hashes:
                    priority_hashes.append(h)
            for h in re.findall(r'createServerReference\("([0-9a-f]{40,44})"', js):
                if h not in priority_hashes:
                    priority_hashes.append(h)

            if any(k in js for k in ("tradingStatus", "comexAuction", "hasToken", "todays-trade", "menuData")):
                for h in re.findall(r'"([0-9a-f]{40,44})"', js):
                    if h not in priority_hashes:
                        priority_hashes.append(h)
            else:
                for h in re.findall(r'"([0-9a-f]{40,44})"', js):
                    if h not in other_hashes and h not in priority_hashes:
                        other_hashes.append(h)
        except Exception:
            continue

    return priority_hashes + other_hashes

def resolve_mse_session():
    """
    Сесс үүсгэж, шинэ mseSessionToken авна.
    DEFAULT_NEXT_ACTION дээр HTTP 404/410 ирвэл дэмий давтахгүйгээр
    шууд шинэ хэш хайх горим руу шилжинэ.
    """
    session = create_clean_mse_session()
    refresh_mse_session_token(session)

    for attempt in range(1, 3):
        try:
            _, parsed = call_mse_endpoint(session, "tradingStatus1Count", DEFAULT_NEXT_ACTION)
            if isinstance(parsed, dict):
                print(f"✅ Үндсэн Next-Action амжилттай холбогдлоо: {DEFAULT_NEXT_ACTION}")
                return session, DEFAULT_NEXT_ACTION
            raise RuntimeError(f"COUNT хариу dict биш: {type(parsed).__name__}")
        except Exception as e:
            err_msg = str(e)
            print(f"⚠️ Оролдлого {attempt} ({DEFAULT_NEXT_ACTION[:12]}...): {err_msg}")
            if "HTTP 404" in err_msg or "HTTP 410" in err_msg:
                break
            session = create_clean_mse_session()
            refresh_mse_session_token(session)

    candidates = discover_candidate_actions(session)
    for h in candidates:
        if h == DEFAULT_NEXT_ACTION:
            continue
        try:
            _, parsed = call_mse_endpoint(session, "tradingStatus1Count", h)
            if isinstance(parsed, dict):
                print(f"✅ Шинэ Next-Action автоматаар олдлоо: {h}")
                print(f"   ℹ️ GitHub Secrets -> MSE_NEXT_ACTION утгыг '{h}' болгож шинэчилбэл илүү хурдан ажиллана.")
                return session, h
        except Exception:
            continue

    return session, DEFAULT_NEXT_ACTION

# ==========================================
# 5. COMEX (УУЛ УУРХАЙН БИРЖ) ТАТАХ ХЭСЭГ — 2 ЭХ СУРВАЛЖТАЙ
# ==========================================

def format_growth_str(growth):
    raw = str(growth or "").strip()
    cleaned = raw.replace("%", "").replace("+", "").replace(",", "").strip()
    try:
        num = float(cleaned)
    except ValueError:
        num = None

    if num == 0:
        return "➖ Өөрчлөлтгүй"
    if num is not None and num < 0:
        return f"▼ {raw} буурсан"
    if num is not None and num > 0:
        return f"▲ +{raw.lstrip('+')} өссөн"
    return raw or "➖ Өөрчлөлтгүй"

def format_comex_summary(trades, date_str, source_url):
    """COMEX хэлцлүүдийн жагсаалтаас нэгдсэн Telegram мессеж бүрдүүлнэ."""
    if not trades:
        return None

    total_tons = sum(t.get("tons", 0.0) for t in trades)
    total_usd = sum(t.get("amt", 0.0) for t in trades if t.get("cur") == "USD")
    total_cny = sum(t.get("amt", 0.0) for t in trades if t.get("cur") == "CNY")
    total_mnt = sum(t.get("amt", 0.0) for t in trades if t.get("cur") == "MNT")

    text = f"📊 *COMEX — {date_str} УУЛ УУРХАЙН АРИЛЖААНЫ ТОЙМ*\n\n"
    text += f"📦 *Нийт борлуулалт:* {total_tons:,.0f} тонн\n"

    val_strs = []
    if total_usd > 0:
        val_strs.append(f"${total_usd / 1e6:,.2f} сая")
    if total_cny > 0:
        val_strs.append(f"{total_cny / 1e6:,.2f} сая CNY")
    if total_mnt > 0:
        val_strs.append(f"{total_mnt / 1e6:,.2f} сая ₮")
    if val_strs:
        text += f"💰 *Үнийн дүн:* {' | '.join(val_strs)}\n"
    text += "\n" + "—" * 20 + "\n\n"

    emojis = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
    for i, t in enumerate(trades):
        emoji = emojis[i] if i < len(emojis) else "🔹"
        comp = t.get("company", "Тодорхойгүй")
        typ = t.get("type", "Бүтээгдэхүүн")
        qty = t.get("tons", 0.0)
        price = t.get("price", "-")
        growth_str = format_growth_str(t.get("growth", "0%"))

        item_total = t.get("total", "-")
        amt = t.get("amt")
        cur = t.get("cur")
        if amt is not None and amt > 0 and cur:
            if cur == "USD":
                item_total = f"${amt / 1e6:,.2f} сая"
            elif cur == "CNY":
                item_total = f"{amt / 1e6:,.2f} сая CNY"
            elif cur == "MNT":
                item_total = f"{amt / 1e6:,.2f} сая ₮"

        text += f"{emoji} *{comp}* | _{typ}_\n"
        text += f"▪️ *Хэмжээ:* {qty:,.0f} тонн\n"
        text += f"▪️ *Хаалтын ханш:* {price} ({growth_str})\n"
        text += f"▪️ *Нийт дүн:* {item_total}\n\n"

    text += f"🔗 [Дэлгэрэнгүй унших]({source_url})"
    return text

def _apply_comex_kv(info, key_raw, val_raw):
    """COMEX хүснэгтийн нэг (түлхүүр, утга) хосыг info толь бичигт онооно."""
    key = key_raw.strip().lower()
    val = val_raw.strip()
    if not val or val in ("nan", "None", "-", "—"):
        return

    non_name_seller_keys = (
        "худалдан", "хаяг", "байршил", "утас", "мэйл", "майл",
        "цахим", "регистр", "данс", "банк", "төлөөл", "вэб", "веб",
    )

    if "худалдагч" in key and "нэр" in key and "худалдан" not in key:
        info["company"] = val
    elif (
        "худалдагч" in key
        and "company" not in info
        and not any(bad in key for bad in non_name_seller_keys)
    ):
        info["company"] = val
    elif "ангилал" in key or "бүтээгдэхүүний төрөл" in key:
        info["type"] = val.split("/")[0].strip()
    elif "хэлцэл хийгдсэн үнэ" in key or ("хэлцэл" in key and "үнэ" in key):
        info["price"] = val
    elif "өсөлт" in key:
        info["growth"] = val
    elif "нийт үнийн дүн" in key or ("нийт" in key and "дүн" in key):
        info["total"] = val
        amt_m = re.search(r"([\d,\.]+)\s*(USD|CNY|MNT)", val, re.IGNORECASE)
        if amt_m:
            info["amt"] = to_number(amt_m.group(1))
            info["cur"] = amt_m.group(2).upper()
        else:
            num = extract_first_number(val)
            if num is not None and num > 0:
                info["amt"] = num
    elif "хэмжээ" in key and "тонн" in key:
        if "арилжсан" in key or "tons" not in info:
            tons = parse_lot_tons(val)
            if tons > 0:
                info["tons"] = tons
    elif "тоо хэмжээ" in key and "tons" not in info:
        tons = parse_lot_tons(val)
        if tons > 0:
            info["tons"] = tons

def _extract_trades_from_grid(grid):
    """Босоо (row[0]=түлхүүр) болон хэвтээ (grid[0]=гарчиг) хүснэгтийн аль алиныг нь задална."""
    trades = []
    if not grid or len(grid) < 2:
        return trades

    # 1. Босоо бүтэц (comex.mse.mn-ийн үндсэн загвар: 0-р багана = талбарын нэр, 1..N багана = хэлцэл)
    col0_text = " ".join(r[0].lower() for r in grid if r)
    if "худалдагч" in col0_text:
        max_cols = max(len(r) for r in grid)
        for col in range(1, max_cols):
            info = {}
            for row in grid:
                if len(row) > col:
                    _apply_comex_kv(info, row[0], row[col])
            deal_price = extract_first_number(info.get("price")) or 0.0
            if "company" in info and (deal_price > 0 or info.get("amt", 0.0) > 0):
                trades.append(info)
        return trades

    # 2. Хэвтээ бүтэц (0-р мөр = гарчиг, 1..M мөр = хэлцэл)
    headers = grid[0]
    if any("худалдагч" in h.lower() for h in headers):
        for row in grid[1:]:
            info = {}
            for col_i, hdr in enumerate(headers):
                if col_i < len(row):
                    _apply_comex_kv(info, hdr, row[col_i])
            deal_price = extract_first_number(info.get("price")) or 0.0
            if "company" in info and (deal_price > 0 or info.get("amt", 0.0) > 0):
                trades.append(info)
    return trades

def parse_comex_table(url, date_str, session=None):
    try:
        client = session or create_comex_session()
        r = client.get(url, headers=COMEX_HEADERS, timeout=20, verify=False)
        print(f"   ℹ️ COMEX URL HTTP {r.status_code}: {url} (SIZE={len(r.content):,})")
        if r.status_code != 200:
            return None

        soup = BeautifulSoup(r.text, "html.parser")
        tables = soup.find_all("table")
        if not tables:
            print("   ℹ️ COMEX хуудсанд хүснэгт (<table>) олдсонгүй.")
            return None

        trades = []
        sample_keys = []
        for table in tables:
            grid = [
                [td.get_text(" ", strip=True) for td in tr.find_all(["td", "th"])]
                for tr in table.find_all("tr")
            ]
            grid = [g for g in grid if g]
            if not grid:
                continue
            if not sample_keys:
                sample_keys = [r[0][:40] for r in grid[:6] if r]
            trades.extend(_extract_trades_from_grid(grid))

        if not trades:
            print(f"   ℹ️ COMEX хүснэгт ({len(tables)} ш) дотор амжилттай хэлцэл олдсонгүй. Жишээ мөрүүд: {sample_keys}")
            return None

        return format_comex_summary(trades, date_str, url)
    except Exception as e:
        print(f"❌ COMEX хүснэгт задлахад алдаа ({url}): {e}")
        return None

def fetch_comex_from_mse_action(mse_session, mse_action, trade_dt):
    """
    2-Р ЭХ СУРВАЛЖ (Fallback): comex.mse.mn өдрийн хуудсаа хоцроосон эсвэл нийтлээгүй үед
    mse.mn/trade дээрх comexAuction Server Action-аас тухайн өдрийн (trade_dt) амжилттай
    хэлцлүүдийг шууд татаж бүрдүүлнэ.
    """
    if mse_session is None or not mse_action:
        return None

    target_ymd = trade_dt.strftime("%Y-%m-%d")
    date_formatted = trade_dt.strftime("%Y.%m.%d")
    print(f"   🔄 Fallback: mse.mn comexAuction-аас {target_ymd} өдрийн хэлцлүүдийг шалгаж байна...")

    attempts = [
        (MSE_TRADE_URL, MSE_TRADE_ROUTER_STATE_TREE),
        (MSE_URL, NEXT_ROUTER_STATE_TREE),
    ]

    items = None
    for t_url, r_tree in attempts:
        try:
            resp, _ = call_mse_endpoint(
                mse_session,
                "comexAuction",
                mse_action,
                parameter="?lang=mn&page=1&perPage=100",
                target_url=t_url,
                router_state_tree=r_tree,
            )
            parsed_items = parse_comex_auction_rsc(resp.content.decode("utf-8", errors="ignore"))
            if isinstance(parsed_items, list) and len(parsed_items) > 0:
                items = parsed_items
                print(f"   ✅ comexAuction-аас {len(items)} сүүлийн хэлцэл ирлээ ({t_url}).")
                break
        except Exception as e:
            print(f"   ⚠️ comexAuction дуудахад алдаа ({t_url}): {e}")

    if not items:
        return None

    trades = []
    for item in items:
        if not isinstance(item, dict):
            continue
        item_ymd = extract_item_ymd(item.get("starttime"))
        if item_ymd != target_ymd:
            continue

        price_raw = item.get("price")
        deal_price = extract_first_number(price_raw)
        if deal_price is None or deal_price <= 0:
            continue

        company = fix_encoding(item.get("name", ""))
        category = fix_encoding(item.get("categoryName", "")).split("/")[0].strip()
        tons = extract_first_number(item.get("lot")) or 0.0
        min_p = item.get("min_price")
        growth = item.get("per") if item.get("per") is not None else "0%"
        total_raw = item.get("total")
        total_str = str(total_raw).strip() if total_raw is not None else "-"
        price_str = str(price_raw).strip()

        curr_m = re.search(r"(USD|CNY|MNT)", f"{price_str} {min_p or ''} {total_str}", re.IGNORECASE)
        cur = curr_m.group(1).upper() if curr_m else None
        if cur and cur not in price_str.upper():
            price_str = f"{price_str} {cur}"

        amt = extract_first_number(total_str)
        if (amt is None or amt <= 0) and tons > 0 and deal_price > 0:
            amt = tons * deal_price

        info = {
            "company": company or "Тодорхойгүй",
            "type": category or "Бүтээгдэхүүн",
            "tons": tons,
            "price": price_str,
            "growth": str(growth),
            "total": total_str,
        }
        if amt is not None and amt > 0:
            info["amt"] = amt
        if cur:
            info["cur"] = cur

        trades.append(info)

    if not trades:
        print(f"   ℹ️ comexAuction дээр {target_ymd} өдрийн амжилттай хэлцэл олдсонгүй.")
        return None

    print(f"   ✅ comexAuction-аас {target_ymd} өдрийн {len(trades)} амжилттай хэлцэл олдлоо.")
    return format_comex_summary(trades, date_formatted, MSE_TRADE_URL)

def fetch_comex_news(trade_dt, mse_session=None, mse_action=None):
    """
    resolve_trade_date()-ээр баталгаажсан бодит арилжааны огноо (trade_dt)-оор
    COMEX-ийн мэдээг 2 эх сурвалжаас дараалан шалгаж татна:
      1) comex.mse.mn (Laravel сесс + шууд URL + жагсаалтын хуудас)
      2) mse.mn/trade -> comexAuction Server Action (comex.mse.mn хоцорсон/404 үед)
    """
    print(f"\n🔎 COMEX (Уул уурхайн бирж) шалгаж байна ({trade_dt})...")
    ymd = trade_dt.strftime("%Y-%m-%d")
    date_formatted = trade_dt.strftime("%Y.%m.%d")

    comex_session = create_comex_session()
    list_html = ""

    # 1. Жагсаалтын хуудсаар орж Laravel XSRF-TOKEN & comex_session күүкигээ авна
    try:
        r_list = comex_session.get(COMEX_LIST_URL, headers=COMEX_HEADERS, timeout=20, verify=False)
        print(f"   🍪 COMEX сесс (HTTP {r_list.status_code}): cookies={list(comex_session.cookies.keys())}")
        if r_list.status_code == 200:
            list_html = r_list.text
    except Exception as e:
        print(f"   ⚠️ COMEX жагсаалтын хуудас дуудахад алдаа: {e}")

    # 2. Шууд огнооны URL-аар татах: https://comex.mse.mn/show_trading_infos/YYYY-MM-DD
    direct_url = f"{COMEX_LIST_URL}/{ymd}"
    parsed_direct = parse_comex_table(direct_url, date_formatted, session=comex_session)
    if parsed_direct:
        print(f"   ✅ COMEX мэдээ шууд URL-аас амжилттай татагдлаа: {direct_url}")
        return parsed_direct

    # 3. Жагсаалтын хуудаснаас тухайн огнооны линкийг уян хатан хайх
    matched_stub = None
    if list_html:
        date_patterns = [
            ymd,
            date_formatted,
            f"{trade_dt.month:02d}-р сарын {trade_dt.day:02d}",
            f"{trade_dt.month}-р сарын {trade_dt.day}",
            f"{trade_dt.month:02d} дугаар сарын {trade_dt.day:02d}",
            f"{trade_dt.month} дугаар сарын {trade_dt.day}",
        ]
        try:
            soup = BeautifulSoup(list_html, "html.parser")
            for a in soup.find_all("a", href=True):
                href = a["href"].strip()
                title = re.sub(r"\s+", " ", a.get_text()).strip()
                title_lower = title.lower()

                matched_href = ymd in href
                matched_title = (
                    len(title) >= 15
                    and "арилжааны мэдээ" in title_lower
                    and any(pat.lower() in title_lower for pat in date_patterns)
                )

                if matched_href or matched_title:
                    link = urljoin(COMEX_BASE_URL, href)
                    print(f"   ✅ COMEX линк олдлоо: {link} ({title})")
                    if link != direct_url:
                        parsed_text = parse_comex_table(link, date_formatted, session=comex_session)
                        if parsed_text:
                            return parsed_text
                    matched_stub = f"📊 *COMEX — {date_formatted} (Уул уурхай)*\n\n{title}\n\n🔗 [Дэлгэрэнгүй унших]({link})"
                    break
        except Exception as e:
            print(f"❌ COMEX жагсаалт задлахад алдаа: {e}")

    # 4. Fallback: mse.mn comexAuction Server Action-аас тухайн өдрийн амжилттай хэлцлүүдийг татах
    mse_comex_text = fetch_comex_from_mse_action(mse_session, mse_action, trade_dt)
    if mse_comex_text:
        return mse_comex_text

    return matched_stub

# ==========================================
# 6. БОДИТ АРИЛЖААНЫ ОГНОО & МХБ ДАТА ТАТАХ
# ==========================================

def resolve_trade_date(update_time=None, now=None):
    """
    Тайлангийн огноо = өгөгдлийн БОДИТ арилжааны өдөр, ажиллуулсан өдөр БИШ.
    1) МХБ-ийн updateTime хариунаас огноо гарвал түүнийг ашиглана.
    2) Үгүй бол Улаанбаатарын цагаар: ажлын өдрийн 10:00-оос өмнө эсвэл амралтын өдөр бол сүүлчийн ажлын өдөр.
    """
    now = now or datetime.now(UB_TZ)
    text = update_time if isinstance(update_time, str) else json.dumps(update_time or "", ensure_ascii=False)
    m = re.search(r"(20\d{2})[-./](\d{1,2})[-./](\d{1,2})", text)
    if m:
        try:
            d = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date()
            if d <= now.date():
                return d
        except ValueError:
            pass
    d = now.date()
    if now.weekday() < 5 and now.hour < 10:
        d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d

def fetch_mse_data(mn_now):
    print("=" * 70)
    print("МХБ ӨДРИЙН АРИЛЖААНЫ DATA ТАТАЛТ")
    print("=" * 70)

    session, active_action = resolve_mse_session()

    upd_parsed = None
    try:
        _, upd_parsed = call_mse_endpoint(session, "updateTime", active_action, parameter="")
        print(f"🕒 МХБ сервер дээрх updateTime: {upd_parsed!r}")
    except Exception as e:
        print(f"⚠️ updateTime шалгахад алдаа: {e}")

    all_records = []
    validation = []

    print("\n📊 ҮНДСЭН DATA ENDPOINT-ҮҮД\n")

    for order, (endpoint, category, currency) in enumerate(DATA_ENDPOINTS, 1):
        print(f"[{order:02d}/{len(DATA_ENDPOINTS)}] {category:<45} {endpoint}")
        try:
            response, parsed = call_mse_endpoint(session, endpoint, active_action)
            if not isinstance(parsed, list):
                print(f"   ⚠️ LIST биш: {type(parsed).__name__}")
                validation.append({
                    "endpoint": endpoint, "category": category,
                    "expected": None, "actual": 0, "status": "EMPTY/NOT_LIST"
                })
                continue

            actual_count = len(parsed)
            print(f"   HTTP={response.status_code} SIZE={len(response.content):,} ROWS={actual_count}")

            validation.append({
                "endpoint": endpoint, "category": category,
                "expected": None, "actual": actual_count, "status": "OK"
            })

            for obj in parsed:
                if not isinstance(obj, dict):
                    continue
                raw_ticker = (
                    obj.get("companySymbol")
                    or obj.get("bondSymbol")
                    or obj.get("symbol")
                    or obj.get("code")
                )
                ticker = str(raw_ticker).strip() if raw_ticker is not None else ""
                if not ticker:
                    continue

                turnover = to_number(obj.get("Turnover"))
                volume = to_number(obj.get("Volume"))
                change_pct = to_number(obj.get("changePercentage"))
                previous_close = to_number(obj.get("PreviousClose"))
                closing_price = to_number(obj.get("ClosingPrice"))

                if change_pct == 0 and previous_close > 0 and closing_price > 0:
                    change_pct = round(((closing_price - previous_close) / previous_close) * 100, 2)

                all_records.append({
                    "Дараалал": order,
                    "Endpoint": endpoint,
                    "Ангилал": category,
                    "Валют": currency,
                    "Тикер": ticker,
                    "Код": obj.get("code"),
                    "Нээлт": to_number(obj.get("OpeningPrice")),
                    "Дээд": to_number(obj.get("HighPrice")),
                    "Доод": to_number(obj.get("LowPrice")),
                    "Сүүлийн ханш": to_number(obj.get("LastTradedPrice")),
                    "Өмнөх хаалт": previous_close,
                    "Хаалтын ханш": closing_price,
                    "Өөрчлөлт": to_number(obj.get("Changes")),
                    "Өөрчлөлт %": change_pct,
                    "Ширхэг": volume,
                    "Дүн": turnover,
                    "Авах тоо": to_number(obj.get("BuyOrderQty")),
                    "Авах үнэ": to_number(obj.get("HighestBidPrice")),
                    "Зарах тоо": to_number(obj.get("SellOrderQty")),
                    "Зарах үнэ": to_number(obj.get("LowestOfferPrice")),
                })
        except Exception as e:
            print(f"   ❌ АЛДАА: {e}")
            validation.append({
                "endpoint": endpoint, "category": category,
                "expected": None, "actual": 0, "status": f"ERROR: {e}"
            })

    df = pd.DataFrame(all_records)

    print("\n" + "=" * 70)
    print("COUNT ENDPOINT-ҮҮДИЙН ШАЛГАЛТ")
    print("=" * 70)

    count_data = {}
    for count_endpoint, category in COUNT_ENDPOINTS:
        print(f"\n{count_endpoint:<28} {category}")
        try:
            response, parsed = call_mse_endpoint(session, count_endpoint, active_action)
            if not isinstance(parsed, dict):
                print("   ⚠️ COUNT response object биш")
                continue

            company_count = int(to_number(parsed.get("company_count")))
            volume = to_number(parsed.get("volume"))
            turnover = to_number(parsed.get("turnover"))

            count_data[count_endpoint] = {
                "category": category, "company_count": company_count,
                "volume": volume, "turnover": turnover,
            }

            print(f"   Company: {company_count:,} | Volume: {volume:,.0f} | Turnover: {turnover:,.2f}")

            data_endpoint = count_endpoint.replace("Count", "")
            if not df.empty:
                subset = df[df["Endpoint"] == data_endpoint]
                actual_company_count = len(subset)
                actual_volume = subset["Ширхэг"].sum()
                actual_turnover = subset["Дүн"].sum()
            else:
                actual_company_count, actual_volume, actual_turnover = 0, 0, 0

            company_ok = (actual_company_count == company_count)
            volume_ok = (abs(actual_volume - volume) < 0.01)
            turnover_ok = (abs(actual_turnover - turnover) < 0.01)

            print("   Company check : " + ("✅" if company_ok else "❌"))
            print("   Volume check  : " + ("✅" if volume_ok else "❌"))
            print("   Turnover check: " + ("✅" if turnover_ok else "❌"))

            for item in validation:
                if item["endpoint"] == data_endpoint:
                    item["expected"] = company_count
                    item["count_check"] = "OK" if (company_ok and volume_ok and turnover_ok) else "MISMATCH"
                    item["count_volume"] = volume
                    item["actual_volume"] = actual_volume
                    item["count_turnover"] = turnover
                    item["actual_turnover"] = actual_turnover
                    break
        except Exception as e:
            print(f"   ❌ COUNT ERROR: {e}")

    td = resolve_trade_date(upd_parsed, now=mn_now)
    print(f"📅 Тайлангийн огноо: {td} (updateTime={upd_parsed!r})")
    trade_date = f"{td.year} ОНЫ {td.month} ДҮГЭЭР САРЫН {td.day}-НЫ ӨДРИЙН"
    validation_df = pd.DataFrame(validation)
    return df, td, trade_date, count_data, validation_df, session, active_action

# ==========================================
# 7. TEXT SUMMARY (ТИКЕР КОДТОЙ БАГЦЫН АРИЛЖАА)
# ==========================================

def _format_ticker_section(sub_df, title, is_usd=False):
    active = sub_df[sub_df["Дүн"] > 0]
    if active.empty:
        return ""
    grouped = (
        active.groupby("Тикер", as_index=False)
        .agg({"Ширхэг": "sum", "Дүн": "sum"})
        .sort_values("Дүн", ascending=False)
    )
    out = f"{title}\n"
    for _, row in grouped.iterrows():
        amt_txt = f"${row['Дүн']:,.2f}" if is_usd else f"{row['Дүн']:,.0f} ₮"
        out += f"▪️ *{row['Тикер']}* — {row['Ширхэг']:,.0f} ширхэг | {amt_txt}\n"
    if len(grouped) > 1:
        total_amt = f"${active['Дүн'].sum():,.2f}" if is_usd else f"{active['Дүн'].sum():,.0f} ₮"
        out += f"▪️ Нийт: {active['Ширхэг'].sum():,.0f} ширхэг | {total_amt}\n"
    return out + "\n"

def generate_summary_text(df, trade_date, count_data):
    if df.empty:
        return f"📊 *МХБ — {trade_date} АРИЛЖААНЫ ТОЙМ*\n\n⚠️ Арилжааны дата олдсонгүй."

    mnt_df = df[df["Валют"] == "MNT"]
    usd_df = df[df["Валют"] == "USD"]

    stocks_and_funds = df[
        df["Ангилал"].isin([
            "Хувьцаат компанийн I ангилал",
            "Хувьцаат компанийн II ангилал",
            "Хувьцаат компанийн III ангилал",
            "Хөрөнгө оруулалтын сан",
        ])
    ].copy()

    text = f"📊 *МХБ — {trade_date} АРИЛЖААНЫ ТОЙМ*\n\n"
    text += f"💰 Нийт MNT арилжаа: {mnt_df['Дүн'].sum():,.0f} ₮\n"
    if not usd_df.empty and usd_df["Дүн"].sum() > 0:
        text += f"💵 Нийт USD арилжаа: {usd_df['Дүн'].sum():,.2f} USD\n"
    text += "\n"

    stock_qty = stocks_and_funds["Ширхэг"].sum()
    stock_turnover = stocks_and_funds["Дүн"].sum()

    text += f"📈 Хувьцаа + сангийн арилжаа: {stock_turnover:,.0f} ₮\n"
    text += f"📦 Арилжаалсан хэмжээ: {stock_qty:,.0f} ширхэг\n\n"

    top10 = stocks_and_funds.sort_values("Дүн", ascending=False).head(10)
    if not top10.empty and top10["Дүн"].sum() > 0:
        text += "🏆 *Хамгийн их үнийн дүнтэй TOP 10:*\n"
        for i, (_, row) in enumerate(top10.iterrows(), 1):
            text += f"{i}. {row['Тикер']} — {row['Дүн']:,.0f} ₮\n"
        text += "\n"

    gainers = stocks_and_funds[stocks_and_funds["Өөрчлөлт %"] > 0].sort_values("Өөрчлөлт %", ascending=False).head(3)
    if not gainers.empty:
        text += "📈 *Хамгийн их өсөлттэй:*\n"
        for _, row in gainers.iterrows():
            text += f"🟩 {row['Тикер']} +{row['Өөрчлөлт %']:.2f}%\n"
        text += "\n"

    losers = stocks_and_funds[stocks_and_funds["Өөрчлөлт %"] < 0].sort_values("Өөрчлөлт %", ascending=True).head(3)
    if not losers.empty:
        text += "📉 *Хамгийн их бууралттай:*\n"
        for _, row in losers.iterrows():
            text += f"🟥 {row['Тикер']} {row['Өөрчлөлт %']:.2f}%\n"
        text += "\n"

    funds_df = df[df["Ангилал"] == "Хөрөнгө оруулалтын сан"]
    if not funds_df.empty and funds_df["Дүн"].sum() > 0:
        text += "🏦 *Хөрөнгө оруулалтын сан:*\n"
        text += f"▪️ Сангийн тоо: {len(funds_df[funds_df['Дүн'] > 0])}\n"
        text += f"▪️ Арилжаалсан нэгж эрх: {funds_df['Ширхэг'].sum():,.0f}\n"
        text += f"▪️ Нийт үнийн дүн: {funds_df['Дүн'].sum():,.0f} ₮\n\n"

    bonds_df = df[df["Ангилал"] == "Компанийн бондын хоёрдогч зах зээлийн арилжаа"]
    if not bonds_df.empty and bonds_df["Дүн"].sum() > 0:
        text += "📄 *Компанийн бонд:*\n"
        text += f"▪️ Бондын төрөл тоо: {len(bonds_df[bonds_df['Дүн'] > 0])}\n"
        text += f"▪️ Тоо ширхэг: {bonds_df['Ширхэг'].sum():,.0f}\n"
        text += f"▪️ Нийт үнийн дүн: {bonds_df['Дүн'].sum():,.0f} ₮\n\n"

    usd_bonds = df[df["Ангилал"] == "Компанийн бондын хоёрдогч зах зээл USD"]
    if not usd_bonds.empty and usd_bonds["Дүн"].sum() > 0:
        text += "💵 *Компанийн бонд (USD):*\n"
        text += f"▪️ Тоо ширхэг: {usd_bonds['Ширхэг'].sum():,.0f}\n"
        text += f"▪️ Нийт үнийн дүн: ${usd_bonds['Дүн'].sum():,.2f}\n\n"

    abs_df = df[df["Ангилал"] == "Хөрөнгөөр баталгаажсан үнэт цаас"]
    if not abs_df.empty and abs_df["Дүн"].sum() > 0:
        text += "📜 *Хөрөнгөөр баталгаажсан үнэт цаас (ХБҮЦ):*\n"
        text += f"▪️ Тоо ширхэг: {abs_df['Ширхэг'].sum():,.0f}\n"
        text += f"▪️ Нийт үнийн дүн: {abs_df['Дүн'].sum():,.0f} ₮\n\n"

    zg_df = df[df["Ангилал"] == "ЗГҮЦ хоёрдогч зах зээлийн арилжаа"]
    if not zg_df.empty and zg_df["Дүн"].sum() > 0:
        text += "🏛️ *Засгийн газрын үнэт цаас (ЗГҮЦ):*\n"
        text += f"▪️ Ширхэг: {zg_df['Ширхэг'].sum():,.0f}\n"
        text += f"▪️ Нийт үнийн дүн: {zg_df['Дүн'].sum():,.0f} ₮\n\n"

    text += _format_ticker_section(df[df["Ангилал"] == "Багцын арилжаа"], "📦 *Багцын арилжаа:*", is_usd=False)
    text += _format_ticker_section(df[df["Ангилал"] == "Багцын арилжаа USD"], "📦 *Багцын арилжаа (USD):*", is_usd=True)
    text += _format_ticker_section(df[df["Ангилал"] == "AON арилжаа"], "🤝 *AON арилжаа:*", is_usd=False)

    return text

# ==========================================
# 8. HEATMAP ЗУРАГ БЭЛТГЭХ
# ==========================================

def create_heatmap(df, title):
    heatmap_df = df[
        df["Ангилал"].isin([
            "Хувьцаат компанийн I ангилал",
            "Хувьцаат компанийн II ангилал",
            "Хувьцаат компанийн III ангилал",
        ])
    ].copy()

    heatmap_df = heatmap_df[heatmap_df["Дүн"] > 0]
    if heatmap_df.empty:
        return None

    heatmap_df = heatmap_df.sort_values("Дүн", ascending=False)
    fig, ax = plt.subplots(figsize=(12, 9))
    sizes = heatmap_df["Дүн"].values
    normed = squarify.normalize_sizes(sizes, 100, 100)
    rects = squarify.squarify(normed, 0, 0, 100, 100)

    colors = []
    for change in heatmap_df["Өөрчлөлт %"]:
        if change > 0:
            colors.append("#2ca02c")
        elif change < 0:
            colors.append("#d62728")
        else:
            colors.append("#7f7f7f")

    for i, (rect, (_, row)) in enumerate(zip(rects, heatmap_df.iterrows())):
        ax.add_patch(
            plt.Rectangle(
                (rect["x"], rect["y"]), rect["dx"], rect["dy"],
                facecolor=colors[i], edgecolor="white", linewidth=2, alpha=0.9
            )
        )
        ratio = (rect["dx"] * rect["dy"]) / 10000
        font_size = max(7, min(24, int(7 + (28 - 7) * np.sqrt(ratio))))
        change = row["Өөрчлөлт %"]
        sign = "+" if change > 0 else ""
        if ratio < 0.02:
            label = row["Тикер"]
        else:
            label = f"{row['Тикер']}\n{sign}{change:.2f}%\n{row['Дүн']:,.0f} ₮"

        ax.text(
            rect["x"] + rect["dx"] / 2, rect["y"] + rect["dy"] / 2,
            label, ha="center", va="center", fontsize=font_size, color="white", fontweight="bold"
        )

    fig.text(0.5, 0.5, "Ganbayar Batsuuri", fontsize=40, color="grey", ha="center", va="center", alpha=0.15, rotation=30)
    plt.title(title, fontsize=16, fontweight="bold", pad=20)
    plt.xlim(0, 100)
    plt.ylim(0, 100)
    plt.axis("off")
    plt.tight_layout()

    buf = io.BytesIO()
    plt.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    plt.close()
    buf.seek(0)
    return buf

# ==========================================
# 9. TELEGRAM ИЛГЭЭХ ФУНКЦҮҮД (RETRY ХАМГААЛАЛТТАЙ)
# ==========================================

def _post_telegram(url, data, photo_buf=None, max_retries=4):
    """Сүлжээ тасрах (ConnectionResetError 104), 429, 5xx алдаанд дахин оролдоно."""
    for attempt in range(1, max_retries + 1):
        try:
            files = None
            if photo_buf is not None:
                photo_buf.seek(0)
                files = {"photo": ("chart.png", photo_buf, "image/png")}

            response = requests.post(url, data=data, files=files, timeout=30)
            if response.ok:
                return response

            if response.status_code == 429:
                wait_sec = 2 * attempt
                try:
                    wait_sec = int(response.json().get("parameters", {}).get("retry_after", wait_sec)) + 1
                except Exception:
                    pass
                print(f"⚠️ Telegram HTTP 429 (оролдлого {attempt}/{max_retries}) — {wait_sec}с хүлээнэ...")
                time.sleep(wait_sec)
                continue

            if response.status_code >= 500 and attempt < max_retries:
                wait_sec = 2 * attempt
                print(f"⚠️ Telegram HTTP {response.status_code} (оролдлого {attempt}/{max_retries}) — {wait_sec}с хүлээнэ...")
                time.sleep(wait_sec)
                continue

            return response
        except requests.exceptions.RequestException as e:
            print(f"⚠️ Telegram холболтын алдаа (оролдлого {attempt}/{max_retries}): {e}")
            if attempt < max_retries:
                time.sleep(2 * attempt)
    return None

def send_telegram_photo(photo_buf, caption=""):
    if not BOT_TOKEN:
        print("⚠️ BOT_TOKEN тохируулагдаагүй.")
        return False
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
    response = _post_telegram(
        url,
        data={"chat_id": CHANNEL, "caption": caption},
        photo_buf=photo_buf,
    )
    if response is None:
        print("❌ Telegram photo илгээлт бүх оролдлогоор амжилтгүй боллоо.")
        return False
    print("Telegram photo status:", response.status_code)
    if not response.ok:
        print("Telegram photo error text:", response.text[:1000])
    return response.ok

def send_telegram_message(text):
    if not BOT_TOKEN:
        print("⚠️ BOT_TOKEN тохируулагдаагүй.")
        return False
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHANNEL,
        "text": text,
        "parse_mode": "Markdown",
        "disable_web_page_preview": True,
    }
    response = _post_telegram(url, data=payload)
    if response is None:
        print("❌ Telegram message илгээлт бүх оролдлогоор амжилтгүй боллоо.")
        return False

    print("Telegram message status:", response.status_code)
    if not response.ok:
        print("Telegram error text:", response.text[:1000])
        if response.status_code == 400 and "parse entities" in response.text.lower():
            print("⚠️ Markdown parse алдаа — энгийн текстээр дахин илгээж байна...")
            plain_payload = {
                "chat_id": CHANNEL,
                "text": text,
                "disable_web_page_preview": True,
            }
            fallback = _post_telegram(url, data=plain_payload)
            if fallback is not None:
                print("Telegram fallback status:", fallback.status_code)
                return fallback.ok
            return False
    return response.ok

# ==========================================
# 10. VALIDATION ХЭВЛЭХ & CSV ХАДГАЛАХ
# ==========================================

def print_validation(validation_df):
    print("\n" + "=" * 90 + "\nMSE DATA VALIDATION\n" + "=" * 90)
    if validation_df.empty:
        print("Validation data байхгүй.")
        return
    for _, row in validation_df.iterrows():
        endpoint = row["endpoint"]
        expected = row.get("expected", None)
        actual = row.get("actual", 0)
        check = row.get("count_check", "-")
        print(f"{endpoint:<28} ROWS={actual:<4} COUNT={expected!s:<4} {check}")

def save_local_data(df, validation_df):
    timestamp = datetime.now(UB_TZ).strftime("%Y%m%d_%H%M%S")
    csv_file = f"mse_today_{timestamp}.csv"
    validation_file = f"mse_validation_{timestamp}.csv"

    df.to_csv(csv_file, index=False, encoding="utf-8-sig")
    validation_df.to_csv(validation_file, index=False, encoding="utf-8-sig")
    print(f"\n💾 Data CSV: {csv_file}\n💾 Validation CSV: {validation_file}")
    return csv_file, validation_file

# ==========================================
# 11. MAIN
# ==========================================

def main():
    mn_now = datetime.now(UB_TZ)
    weekday_names = ["Даваа", "Мягмар", "Лхагва", "Пүрэв", "Баасан", "Бямба", "Ням"]
    print(
        f"\n🚀 МХБ & COMEX ӨДРИЙН АРИЛЖААНЫ БОТ ЭХЭЛЛЭЭ "
        f"({mn_now.strftime('%Y-%m-%d %H:%M')} УБ, {weekday_names[mn_now.weekday()]}, FORCE_RUN={FORCE_RUN})...\n"
    )

    if (
        not FORCE_RUN
        and os.getenv("GITHUB_EVENT_NAME") != "schedule"
        and (mn_now.weekday() == 6 or (mn_now.weekday() == 5 and mn_now.hour >= 10))
    ):
        print(f"⏭️ Өнөөдөр {weekday_names[mn_now.weekday()]} гараг (амралтын өдөр) тул бот зогслоо.")
        return

    max_late_raw = (os.getenv("MAX_LATE_HOURS") or "").strip()
    if os.getenv("GITHUB_EVENT_NAME") == "schedule" and not FORCE_RUN and max_late_raw:
        sched_str = (os.getenv("SCHEDULE_HHMM") or "18:30").strip()
        sh, sm = (int(x) for x in sched_str.split(":"))
        scheduled = mn_now.replace(hour=sh, minute=sm, second=0, microsecond=0)
        if mn_now < scheduled - timedelta(minutes=6):
            scheduled -= timedelta(days=1)
        late_h = (mn_now - scheduled).total_seconds() / 3600
        max_late = float(max_late_raw)
        if not (-0.1 <= late_h <= max_late):
            print(
                f"⏭️ Хуваарьт ажиллалт {late_h:+.1f} цагаар зөрсөн "
                f"({mn_now.strftime('%Y-%m-%d %H:%M')} УБ, хуваарь {sh:02d}:{sm:02d}) — "
                f"буруу цагт мэдээ гаргахгүй тул алгаслаа."
            )
            return

    send_failed = False

    # 1. Үндсэн МХБ дата татах
    df, trade_dt, trade_date, count_data, validation_df, mse_session, mse_action = fetch_mse_data(mn_now)
    print_validation(validation_df)

    minutes = mn_now.hour * 60 + mn_now.minute
    if trade_dt == mn_now.date() and mn_now.weekday() < 5 and 10 * 60 <= minutes < 13 * 60 + 5:
        trade_date += " (ТҮР — АРИЛЖАА ДУУСААГҮЙ)"

    if df.empty:
        print("\n❌ МХБ өгөгдөл олдсонгүй. Суваг руу алдааны мессеж илгээхгүй.")
    else:
        save_local_data(df, validation_df)
        summary_text = generate_summary_text(df, trade_date, count_data)
        print("\n" + "=" * 70 + "\nTELEGRAM SUMMARY\n" + "=" * 70)
        print(summary_text)

        if not send_telegram_message(summary_text):
            print("❌ МХБ-ийн текст мэдээг Telegram руу илгээж чадсангүй.")
            send_failed = True

        heatmap_buf = create_heatmap(df, f"МХБ НЭГДСЭН ЗУРАГ ({trade_date})")
        if heatmap_buf:
            time.sleep(1.0)
            if not send_telegram_photo(heatmap_buf, "📊 МХБ-ийн хувьцааны арилжааны хөдөлгөөн"):
                print("❌ Heatmap зургийг Telegram руу илгээж чадсангүй.")
                send_failed = True

    # 2. COMEX Уул уурхайн биржийн мэдээг МХБ-ийн бодит арилжааны огноогоор (trade_dt) татах
    comex_text = fetch_comex_news(trade_dt, mse_session=mse_session, mse_action=mse_action)
    if comex_text:
        print("\n" + "=" * 70 + "\nCOMEX SUMMARY\n" + "=" * 70)
        print(comex_text)
        time.sleep(1.5)
        print("   ✅ COMEX мэдээ Телеграм руу илгээгдэж байна...")
        if not send_telegram_message(comex_text):
            print("❌ COMEX мэдээг Telegram руу илгээж чадсангүй.")
            send_failed = True
    else:
        print(f"   ℹ️ {trade_dt} өдрийн COMEX мэдээ хоёр эх сурвалжаас аль алинаас нь олдсонгүй.")

    if send_failed:
        print("\n" + "=" * 70 + "\n❌ ЗАРИМ TELEGRAM ИЛГЭЭЛТ АМЖИЛТГҮЙ БОЛЛОО\n" + "=" * 70)
        sys.exit(1)

    print("\n" + "=" * 70 + "\n✅ АЖИЛЛАЖ ДУУСЛАА\n" + "=" * 70)

if __name__ == "__main__":
    main()
