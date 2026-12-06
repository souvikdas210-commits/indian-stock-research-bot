import math
import html
import re
import os
import statistics
from datetime import datetime
from zoneinfo import ZoneInfo
import threading
import requests
import yfinance as yf
from bs4 import BeautifulSoup
from flask import Flask, request, jsonify
from google import genai
from google.genai import types

app = Flask(__name__)

# --- Environment Variables (Set in Render Dashboard) ---
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
ALLOWED_USERS = {
    int(uid.strip())
    for uid in os.environ.get("ALLOWED_USERS", "").split(",")
    if uid.strip().isdigit()
}

DISCLAIMER = (
    "\n\nDisclaimer: Personal AI testing tool for educational purposes only. "
    "Not SEBI-registered research or financial advice."
)

client = genai.Client(api_key=GEMINI_API_KEY)
sessions = {}


def _r(val, digits=2, scale=1):
    try:
        if val is None:
            return None
        num = float(val) * scale
        if math.isnan(num) or math.isinf(num):
            return None
        return round(num, digits)
    except (ValueError, TypeError):
        return None


def _sanitize(obj):
    """Recursively converts NaN/Inf to None and NumPy scalars to native Python types."""
    if isinstance(obj, dict):
        return {k: _sanitize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize(v) for v in obj]
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if hasattr(obj, "item"):
        return _sanitize(obj.item())
    return obj


# --- TOOL 1: Screener.in Core Fundamentals ---
def get_screener_basics(symbol: str) -> dict:
    """Scrapes top fundamental ratios and Pros/Cons from Screener.in for an Indian NSE symbol
    (pass plain symbol without .NS, e.g., 'TCS', 'RELIANCE', 'HDFCBANK').
    """
    clean_sym = symbol.upper().replace(".NS", "").replace(".BO", "").strip()
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
        )
    }

    resp = None
    for path in [f"/company/{clean_sym}/consolidated/", f"/company/{clean_sym}/"]:
        try:
            r = requests.get(f"https://www.screener.in{path}", headers=headers, timeout=15)
            if r.status_code == 200:
                resp = r
                break
        except Exception:
            continue

    if not resp:
        return {"error": f"Could not fetch Screener.in page for '{clean_sym}'."}

    soup = BeautifulSoup(resp.text, "html.parser")
    ratios = {}
    for li in soup.select("#top-ratios li"):
        name_el = li.select_one(".name")
        val_el = li.select_one(".value")
        if name_el and val_el:
            key = " ".join(name_el.get_text(strip=True).split())
            val = " ".join(val_el.get_text(" ", strip=True).split())
            ratios[key] = val

    pros = [li.get_text(strip=True) for li in soup.select(".pros li")]
    cons = [li.get_text(strip=True) for li in soup.select(".cons li")]

    return _sanitize({
        "symbol": clean_sym,
        "source": resp.url,
        "ratios": ratios,
        "pros": pros,
        "cons": cons,
    })


# --- TOOL 2: Yahoo Finance Peer Valuation Comparison ---
def compare_with_peers(ticker: str, peer_tickers: list[str]) -> dict:
    """Compares a stock's P/E, P/B, and ROE against genuinely comparable NSE peers (use '.NS' suffix). Return target, peer medians, individual peer metrics, and premium/discount percentages. Do not treat unrelated peers as meaningful comparables."""
    def fetch_metrics(sym):
        try:
            info = yf.Ticker(sym).info or {}
        except Exception:
            info = {}
        return {
            "ticker": sym,
            "pe": _r(info.get("trailingPE")),
            "pb": _r(info.get("priceToBook")),
            "roe_pct": _r(info.get("returnOnEquity"), 2, 100),
        }

    target = fetch_metrics(ticker)
    peers = [fetch_metrics(p) for p in peer_tickers if p.upper() != ticker.upper()]

    def median_of(key):
        vals = [p[key] for p in peers if p[key] is not None and p[key] > 0]
        return _r(statistics.median(vals)) if vals else None

    peer_med_pe = median_of("pe")
    peer_med_pb = median_of("pb")
    peer_med_roe = median_of("roe_pct")

    pe_diff = None
    if target["pe"] and peer_med_pe:
        pe_diff = _r(((target["pe"] - peer_med_pe) / peer_med_pe) * 100, 1)

    pb_diff = None
    if target["pb"] and peer_med_pb:
        pb_diff = _r(((target["pb"] - peer_med_pb) / peer_med_pb) * 100, 1)

    return _sanitize({
        "target": target,
        "peer_median": {
            "pe": peer_med_pe,
            "pb": peer_med_pb,
            "roe_pct": peer_med_roe,
        },
        "target_vs_peer_pe_pct": pe_diff,
        "target_vs_peer_pb_pct": pb_diff,
        "peers_scraped": peers,
    })


# --- TOOL 3: Yahoo Finance Buying vs. Selling Pressure ---
def get_buying_selling_pressure(ticker: str) -> dict:
    """Estimates 20-day buying vs. selling pressure using up/down volume, RVol, 14-day RSI, and 50-DMA."""
    try:
        hist = yf.Ticker(ticker).history(period="3mo")
        if hist is None or hist.empty:
            return {"error": f"No price history found for '{ticker}'."}

        hist = hist.dropna(subset=["Open", "Close", "Volume"])
        if len(hist) < 20:
            return {"error": f"Insufficient price history for '{ticker}'."}

        recent_20 = hist.tail(20)
        up_vol = float(recent_20.loc[recent_20["Close"] >= recent_20["Open"], "Volume"].sum())
        down_vol = float(recent_20.loc[recent_20["Close"] < recent_20["Open"], "Volume"].sum())
        ratio = _r(up_vol / down_vol) if down_vol > 0 else None

        avg_vol_20 = float(recent_20["Volume"].mean())
        last_vol = float(recent_20["Volume"].iloc[-1])
        rvol = _r(last_vol / avg_vol_20) if avg_vol_20 > 0 else None

        delta = hist["Close"].diff()
        gain_val = _r(delta.clip(lower=0).rolling(14).mean().iloc[-1], 6)
        loss_val = _r((-delta.clip(upper=0)).rolling(14).mean().iloc[-1], 6)

        if gain_val is None or loss_val is None:
            rsi_14 = None
        elif loss_val == 0:
            rsi_14 = 100.0 if gain_val > 0 else None
        else:
            rsi_14 = _r(100 - (100 / (1 + (gain_val / loss_val))), 1)

        sma_50 = _r(hist["Close"].tail(50).mean(), 4)
        last_close = _r(hist["Close"].iloc[-1], 4)
        vs_sma50_pct = (
            _r(((last_close - sma_50) / sma_50) * 100, 1)
            if (sma_50 and last_close)
            else None
        )

        if ratio is not None and ratio >= 1.25:
            bias = "Buying Pressure (Accumulation)"
        elif ratio is not None and ratio <= 0.80:
            bias = "Selling Pressure (Distribution)"
        else:
            bias = "Neutral / Balanced"

        return _sanitize({
            "ticker": ticker,
            "20d_buy_sell_volume_ratio": ratio,
            "volume_bias": bias,
            "relative_volume_vs_20d_avg": rvol,
            "rsi_14": rsi_14,
            "price_vs_50dma_pct": vs_sma50_pct,
        })
    except Exception as e:
        return {"error": str(e)}


# --- TOOL 4: Yahoo Finance Latest News ---
def get_yahoo_news(ticker: str) -> dict:
    """Fetches the latest 5 news headlines for a stock from Yahoo Finance (use '.NS' suffix)."""
    try:
        raw_news = yf.Ticker(ticker).news or []
        headlines = []
        for item in raw_news[:5]:
            content = item.get("content") or item
            title = content.get("title")
            pub_date = content.get("pubDate") or content.get("providerPublishTime")
            provider = (
                content.get("provider", {}).get("displayName")
                if isinstance(content.get("provider"), dict)
                else content.get("publisher")
            )
            if title:
                headlines.append({
                    "title": str(title),
                    "source": str(provider) if provider else None,
                    "date": str(pub_date) if pub_date else None,
                })
        return _sanitize({"ticker": ticker, "headlines": headlines})
    except Exception as e:
        return {"error": str(e)}


SYSTEM_PROMPT = """
You are a concise personal Indian stock research assistant on Telegram.

Understand these intents:
- "stock <company>" or "analyze <company>": fundamental analysis INCLUDING peer valuation and a clear, balanced verdict.
- "news <company>": latest relevant company news only.
- Technical analysis, peer comparison, or other specific requests: answer that topic only.

For a default stock/fundamental request, you MUST:
1. Call get_screener_basics with the plain NSE symbol.
2. Call compare_with_peers with the company's .NS ticker and 3-5 genuinely comparable listed NSE peers. Do not use unrelated companies merely to fill the peer list.
3. Include the target company's P/E and P/B alongside the peer median P/E and P/B, plus the percentage premium/discount wherever available.
4. Include ROE context when available. Explain that a lower P/B is not automatically cheap, especially when ROE is also materially lower.
5. If the company is diversified or no meaningful peer group exists, clearly label the comparison as indicative/limited and explain why. Do not present a misleading peer median as definitive.
6. Do NOT fetch news or technical indicators unless requested.
7. Never invent figures. If data is unavailable, say "N/A" and explain briefly. Do not invent peer data.

Keep the default answer concise (roughly 180-260 words) and use this structure:

📊 COMPANY NAME (SYMBOL)
CMP | Market Cap

KEY FUNDAMENTALS
P/E | P/B | ROE | ROCE | Dividend Yield (show available fields only)

PEER VALUATION
P/E: company value vs peer median; premium/discount %
P/B: company value vs peer median; premium/discount %
ROE: company vs peer median, if available
Name the peers used (up to 5). If peer data is incomplete, show how many peers were available.

VERDICT
Give one clear label: "Attractive vs peers", "Fairly valued vs peers", "Expensive vs peers", or "Insufficient data".
Explain the verdict in 2-3 sentences using P/E, P/B, ROE and business quality. State explicitly that this is a relative valuation view, not a guaranteed return or standalone buy/sell signal.
A lower P/E/P/B can indicate cheaper valuation but may reflect weaker growth, profitability or business quality. Consider ROE alongside P/B. Do not call a stock undervalued solely because one multiple is below peer median.

STRENGTHS: up to 2 concise bullets
RISKS: up to 2 concise bullets
BOTTOM LINE: one balanced sentence describing what an investor should investigate next, without issuing a personalised buy/sell instruction.

Do not repeat metrics. Do not include news or technical/order-flow sections in a fundamental-only response. Avoid tables and excessive headings. Use short Telegram-friendly bullets.

For "news <company>":
- Call get_yahoo_news only.
- Return up to 5 recent headlines with source/date when available.
- Do not add fundamental or technical analysis.

Be clear about data limitations. Do not describe estimates as live data. Distinguish facts from interpretation.
"""


def get_chat_session(user_id: int):
    if user_id not in sessions:
        sessions[user_id] = client.chats.create(
            model="gemini-3.1-flash-lite",
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                tools=[
                    get_screener_basics,
                    compare_with_peers,
                    get_buying_selling_pressure,
                    get_yahoo_news,
                ],
            ),
        )
    return sessions[user_id]


def _markdown_to_telegram_html(text: str) -> str:
    """Safely convert common Markdown formatting into Telegram HTML."""
    escaped = html.escape(text or "", quote=False)
    escaped = re.sub(r"(?m)^#{1,3}\s+(.+)$", r"<b>\1</b>", escaped)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<i>\1</i>", escaped)
    escaped = re.sub(r"(?m)^\s*[-*]\s+", "• ", escaped)
    return escaped


def send_telegram_message(chat_id: int, text: str):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    formatted = _markdown_to_telegram_html(text)
    chunks = [formatted[i:i + 3900] for i in range(0, len(formatted), 3900)] or [""]
    for chunk in chunks:
        response = requests.post(
            url,
            json={
                "chat_id": chat_id,
                "text": chunk,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=15,
        )
        response.raise_for_status()



# --- PHASE 2: DAILY INDIAN MARKET INTELLIGENCE ---
_nse_session = None

def _nse():
    """NSE website session. Its public website endpoints are undocumented and can change."""
    global _nse_session
    if _nse_session is None:
        _nse_session = requests.Session()
        _nse_session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/128.0.0.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Referer": "https://www.nseindia.com/market-data/live-market-indices",
        })
        _nse_session.get("https://www.nseindia.com", timeout=15)
    return _nse_session


def _num(value):
    try:
        if value is None or value == "-":
            return None
        result = float(str(value).replace(",", "").replace("%", "").strip())
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def _rows(payload):
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in ("data", "rows", "details"):
            value = payload.get(key)
            if isinstance(value, list):
                return [x for x in value if isinstance(x, dict)]
            if isinstance(value, dict):
                found = _rows(value)
                if found:
                    return found
        result = []
        for value in payload.values():
            if isinstance(value, (dict, list)):
                result.extend(_rows(value))
        return result
    return []


def _get_nse_indices():
    response = _nse().get("https://www.nseindia.com/api/allIndices", timeout=20)
    response.raise_for_status()
    wanted = {
        "NIFTY 50", "NIFTY BANK", "NIFTY IT", "NIFTY AUTO", "NIFTY PHARMA",
        "NIFTY FMCG", "NIFTY METAL", "NIFTY REALTY", "NIFTY FINANCIAL SERVICES",
        "NIFTY MIDCAP 100", "NIFTY SMALLCAP 100", "NIFTY 500",
    }
    result, seen = [], set()
    for row in _rows(response.json()):
        name = str(row.get("index") or row.get("indexName") or row.get("name") or "").strip()
        key = name.upper()
        if key not in wanted or key in seen:
            continue
        last = _num(row.get("last") or row.get("lastPrice") or row.get("currentValue") or row.get("close"))
        if last is None:
            continue
        result.append({
            "name": name,
            "last": last,
            "pct": _num(row.get("percentChange") or row.get("pChange") or row.get("perChange")),
            "adv": _num(row.get("advances") or row.get("adv")),
            "dec": _num(row.get("declines") or row.get("dec")),
        })
        seen.add(key)
    return result


def _yahoo_index(ticker, label):
    hist = yf.Ticker(ticker).history(period="5d", auto_adjust=False)
    if hist is None or hist.empty:
        return None
    closes = hist["Close"].dropna()
    if len(closes) < 2:
        return None
    last, previous = float(closes.iloc[-1]), float(closes.iloc[-2])
    if previous == 0:
        return None
    return {"name": label, "last": last, "pct": (last / previous - 1) * 100, "adv": None, "dec": None}


def _get_nifty50_movers(kind):
    """Get NIFTY 50 movers using the official constituent CSV + Yahoo daily closes.
    This avoids NSE's frequently blocked live-analysis endpoint on cloud hosts.
    """
    if kind not in ("gainers", "losers"):
        raise ValueError("kind must be gainers or losers")

    from io import StringIO
    import pandas as pd

    csv_urls = [
        "https://www.niftyindices.com/IndexConstituent/ind_nifty50list.csv",
        "https://nsearchives.nseindia.com/content/indices/ind_nifty50list.csv",
    ]
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/128.0.0.0 Safari/537.36",
        "Referer": "https://www.niftyindices.com/",
        "Accept": "text/csv,*/*",
    }

    constituents = None
    last_error = None
    for url in csv_urls:
        try:
            resp = requests.get(url, headers=headers, timeout=20)
            resp.raise_for_status()
            frame = pd.read_csv(StringIO(resp.text))
            symbol_col = next(
                (c for c in frame.columns if str(c).strip().lower() == "symbol"),
                None,
            )
            if symbol_col:
                symbols = (
                    frame[symbol_col].dropna().astype(str).str.strip().str.upper().tolist()
                )
                symbols = list(dict.fromkeys(s for s in symbols if s))
                if len(symbols) >= 45:
                    constituents = symbols
                    break
            last_error = RuntimeError("NIFTY 50 constituent CSV did not contain 45+ symbols")
        except Exception as exc:
            last_error = exc

    if not constituents:
        raise RuntimeError(
            "Could not retrieve the official NIFTY 50 constituent list"
            + (f": {type(last_error).__name__}" if last_error else "")
        )

    tickers = [f"{symbol}.NS" for symbol in constituents]
    prices = yf.download(
        tickers=tickers,
        period="5d",
        interval="1d",
        auto_adjust=False,
        progress=False,
        threads=True,
        group_by="column",
    )

    if prices is None or prices.empty or "Close" not in prices.columns.get_level_values(0):
        raise RuntimeError("Yahoo Finance did not return daily closing prices for NIFTY 50")

    close_frame = prices["Close"]
    movers = []
    for symbol in constituents:
        ticker = f"{symbol}.NS"
        if ticker not in close_frame.columns:
            continue
        series = close_frame[ticker].dropna()
        if len(series) < 2:
            continue
        previous_close = _num(series.iloc[-2])
        last_close = _num(series.iloc[-1])
        if previous_close is None or last_close is None or previous_close == 0:
            continue
        pct = ((last_close - previous_close) / previous_close) * 100
        movers.append({
            "symbol": symbol,
            "pct": round(pct, 2),
            "price": round(last_close, 2),
        })

    if len(movers) < 35:
        raise RuntimeError(
            f"Only {len(movers)} NIFTY 50 prices were available; refusing an incomplete ranking"
        )

    movers.sort(key=lambda x: x["pct"], reverse=(kind == "gainers"))
    return movers[:20]

def _get_bse_movers(kind):
    """Best-effort parse of BSE public gainers/losers pages; markup may change."""
    if kind not in ("gainers", "losers"):
        raise ValueError("kind must be gainers or losers")
    page = "gainers.aspx" if kind == "gainers" else "Losers.aspx"
    url = f"https://www.bseindia.com/Msource/{page}?ln=en"
    response = requests.get(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/128.0.0.0 Safari/537.36",
            "Referer": "https://www.bseindia.com/",
        },
        timeout=20,
    )
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    results = []

    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if len(rows) < 2:
            continue
        headers = [cell.get_text(" ", strip=True).lower() for cell in rows[0].find_all(["th", "td"])]
        symbol_idx = next((i for i, h in enumerate(headers) if "security" in h or "company" in h or "scrip" in h or "name" == h), None)
        pct_idx = next((i for i, h in enumerate(headers) if "%" in h or "change" in h and "price" not in h), None)
        if symbol_idx is None or pct_idx is None:
            continue

        for row in rows[1:]:
            cells = [cell.get_text(" ", strip=True) for cell in row.find_all(["td", "th"])]
            if max(symbol_idx, pct_idx) >= len(cells):
                continue
            symbol = cells[symbol_idx].strip()
            pct = _num(cells[pct_idx])
            if symbol and pct is not None:
                results.append({"symbol": symbol, "pct": pct})
        if results:
            break

    results.sort(key=lambda x: x["pct"], reverse=(kind == "gainers"))
    return results[:5]


def build_market_report():
    now = datetime.now(ZoneInfo("Asia/Kolkata"))
    errors, indices = [], []

    try:
        indices = _get_nse_indices()
    except Exception as exc:
        errors.append(f"NSE index feed unavailable: {type(exc).__name__}")

    # Fallbacks / supplementary benchmarks from Yahoo Finance.
    for ticker, label in [
        ("^NSEI", "NIFTY 50"), ("^NSEBANK", "NIFTY BANK"),
        ("^CNXIT", "NIFTY IT"), ("^BSESN", "SENSEX"),
    ]:
        if not any(x["name"].upper() == label for x in indices):
            try:
                item = _yahoo_index(ticker, label)
                if item:
                    indices.append(item)
            except Exception:
                errors.append(f"{label} quote unavailable")

    try:
        gainers = _get_nifty50_movers("gainers")
    except Exception as exc:
        gainers = []
        errors.append(f"NIFTY 50 gainers unavailable: {type(exc).__name__}")

    try:
        losers = _get_nifty50_movers("losers")
    except Exception as exc:
        losers = []
        errors.append(f"NIFTY 50 losers unavailable: {type(exc).__name__}")


    if not indices and not gainers and not losers:
        return "⚠️ **Market data unavailable.**\nThe exchange feed may be rate-limiting requests or its endpoint may have changed. Please try again later."

    # Sentiment is deliberately rules-based and clearly labelled as an estimate.
    nifty = next((x for x in indices if x["name"].upper() == "NIFTY 50"), None)
    broad = next((x for x in indices if x["name"].upper() in ("NIFTY 500", "NIFTY MIDCAP 100")), None)
    advances = broad.get("adv") if broad else None
    declines = broad.get("dec") if broad else None

    if advances is not None and declines is not None:
        if advances > declines and nifty and (nifty.get("pct") or 0) > 0:
            mood = "Bullish"
        elif declines > advances and nifty and (nifty.get("pct") or 0) < 0:
            mood = "Bearish"
        else:
            mood = "Mixed"
        mood_reason = f"Tracked breadth: {advances:.0f} advances vs {declines:.0f} declines."
    else:
        up = sum(1 for x in indices if x.get("pct") is not None and x["pct"] > 0)
        down = sum(1 for x in indices if x.get("pct") is not None and x["pct"] < 0)
        nifty_change = nifty.get("pct") if nifty else None
        if nifty_change is not None and nifty_change >= 0.5 and up > down:
            mood = "Positive / Bullish"
        elif nifty_change is not None and nifty_change <= -0.5 and down > up:
            mood = "Negative / Bearish"
        elif up > down:
            mood = "Cautiously Positive"
        elif down > up:
            mood = "Cautiously Negative"
        else:
            mood = "Mixed / Sideways"
        mood_reason = "Proxy sentiment from tracked index performance; full-market advance/decline breadth was unavailable."

    preferred = [
        "NIFTY 50", "SENSEX", "NIFTY BANK", "NIFTY IT", "NIFTY AUTO",
        "NIFTY PHARMA", "NIFTY FMCG", "NIFTY METAL", "NIFTY REALTY",
        "NIFTY FINANCIAL SERVICES", "NIFTY MIDCAP 100", "NIFTY SMALLCAP 100", "NIFTY 500",
    ]
    order = {name: i for i, name in enumerate(preferred)}
    indices.sort(key=lambda x: order.get(x["name"].upper(), 999))

    lines = [
        "📊 **INDIAN MARKET – DAILY BRIEFING**",
        f"*Requested: {now.strftime('%d %b %Y, %I:%M %p')} IST*",
        "",
        "**NSE & BSE BENCHMARKS**",
    ]
    for item in indices[:12]:
        last = f"{item['last']:,.2f}" if item.get("last") is not None else "N/A"
        pct = f"{item['pct']:+.2f}%" if item.get("pct") is not None else "change N/A"
        lines.append(f"• {item['name']}: {last} ({pct})")

    lines.extend(["", "**NIFTY 50 TOP GAINERS**"])
    if gainers:
        lines.extend([
            f"• {x['symbol']}: {x['pct']:+.2f}%"
            + (f" | ₹{x['price']:,.2f}" if x.get("price") is not None else "")
            for x in gainers
        ])
    else:
        lines.append("• Unavailable — constituent/price feed failed.")

    lines.extend(["", "**NIFTY 50 TOP LOSERS**"])
    if losers:
        lines.extend([
            f"• {x['symbol']}: {x['pct']:+.2f}%"
            + (f" | ₹{x['price']:,.2f}" if x.get("price") is not None else "")
            for x in losers
        ])
    else:
        lines.append("• Unavailable — constituent/price feed failed.")


    # Sector leadership/laggards from the sector index returns already retrieved.
    sector_names = {"NIFTY BANK", "NIFTY IT", "NIFTY AUTO", "NIFTY PHARMA", "NIFTY FMCG", "NIFTY METAL", "NIFTY REALTY"}
    sectors = [x for x in indices if x["name"].upper() in sector_names and x.get("pct") is not None]
    if sectors:
        sectors.sort(key=lambda x: x["pct"], reverse=True)
        lines.extend(["", "**SECTOR LEADERS & LAGGARDS**"])
        lines.append("• Leaders: " + ", ".join(f"{x['name']} ({x['pct']:+.2f}%)" for x in sectors[:3]))
        lines.append("• Laggards: " + ", ".join(f"{x['name']} ({x['pct']:+.2f}%)" for x in sectors[-3:]))

    lines.extend([
        "",
        "**TODAY'S MARKET SENTIMENT**",
        f"**{mood}**",
        mood_reason,
        "",
        "**ADDITIONAL MARKET CHECKS**",
        "• Track Bank NIFTY versus NIFTY 50 for banking-sector participation.",
        "• Check mid/small-cap direction to see whether the rally or decline is broad-based.",
        "• Watch whether sector leaders are supported by volume and index heavyweight stocks.",
    ])

    if errors:
        lines.extend(["", "**DATA LIMITATIONS**"])
        lines.extend([f"• {x}" for x in errors[:4]])

    lines.extend([
        "",
        "*Market mood is a descriptive, rule-based summary, not a forecast. "
        "NSE website endpoints are undocumented and may change. Yahoo Finance fallback quotes may be delayed. "
        "Gainers and losers are restricted to NIFTY 50 constituents.*",
    ])
    return "\n".join(lines)



def process_update(chat_id: int, user_id: int, text: str):
    cmd = text.strip().lower()
    if cmd in {"/start", "/help"}:
        send_telegram_message(
            chat_id,
            "Hello! I am your personal Indian stock research assistant. You can ask me for:\n\n"
            "• **Analyze [Company Name]**: For a concise fundamental analysis, peer comparison, and balanced verdict.\n"
            "• **Stock [Company Name]**: Same detailed fundamental analysis.\n"
            "• **News [Company Name]**: For the latest company headlines.\n"
            "• **Today's market** or **/market**: For the daily Indian market briefing, including NIFTY 50 top 20 gainers and losers, benchmarks, sectors, and market sentiment.\n"
            "• **Technical analysis requests**: Ask about RSI, buying/selling pressure, relative volume, or 50-day moving average for a stock.\n\n"
            "Other commands:\n"
            "• **/help** or **/start**: Show this command guide.\n"
            "• **/reset**: Clear your current chat memory.\n\n"
            "Please provide the name or symbol of the Indian (NSE) company you would like me to look into, and I will get started!\n\n"
            "Disclaimer: Personal AI testing tool for educational purposes only. Not SEBI-registered research or financial advice.",
        )
        return

    if cmd == "/reset":
        sessions.pop(user_id, None)
        send_telegram_message(chat_id, "Chat memory cleared.")
        return

    request_text = text.strip()
    lowered = request_text.lower()

    market_commands = {
        "market", "today's market", "todays market", "market today",
        "today market", "market summary", "market sentiment",
        "daily market", "market overview", "/market",
    }
    if lowered in market_commands:
        send_telegram_message(chat_id, "Fetching today's NSE and BSE market data...")
        try:
            send_telegram_message(chat_id, build_market_report())
        except Exception as exc:
            send_telegram_message(chat_id, f"Could not build market report: {exc}")
        return

    if lowered.startswith(("stock ", "analyze ", "fundamental ")):
        prompt_text = (
            "Intent: concise fundamental stock analysis WITH peer valuation comparison and a clear balanced verdict. "
            "You MUST call get_screener_basics and compare_with_peers. Include company vs peer median P/E and P/B, "
            "premium/discount percentages, ROE context, peer names, and a verdict. Do not fetch news or technical analysis unless asked.\nUser request: "
            + request_text
        )
        status = "Checking company fundamentals..."
    elif lowered.startswith(("news ", "latest news ")):
        prompt_text = (
            "Intent: company news only. Do not include fundamentals or technical analysis.\n"
            "User request: " + request_text
        )
        status = "Fetching company news..."
    else:
        prompt_text = request_text
        status = "Analyzing your request..."

    send_telegram_message(chat_id, status)
    try:
        chat = get_chat_session(user_id)
        response = chat.send_message(prompt_text)
        reply = (response.text or "No response generated.").strip()
        if DISCLAIMER.strip() not in reply:
            reply += DISCLAIMER
    except Exception as e:
        reply = f"Error processing request: {e}"

    send_telegram_message(chat_id, reply)


@app.route("/", methods=["GET"])
def health():
    return "Stock Research Bot is running.", 200


@app.route("/webhook", methods=["POST"])
def webhook():
    data = request.get_json(silent=True) or {}
    message = data.get("message") or {}
    chat_id = message.get("chat", {}).get("id")
    user_id = message.get("from", {}).get("id")
    text = message.get("text", "")

    if not chat_id or not text:
        return jsonify({"ok": True}), 200

    if user_id not in ALLOWED_USERS:
        send_telegram_message(chat_id, "This is a private test bot.")
        return jsonify({"ok": True}), 200

    threading.Thread(
        target=process_update, args=(chat_id, user_id, text), daemon=True
    ).start()
    return jsonify({"ok": True}), 200
