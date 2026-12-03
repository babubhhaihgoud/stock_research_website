"""
technical_analysis.py
=====================
Technical analysis module for "My Stock Research Dashboard".

Reuses the exact calculation logic, indicators, and swing-trading setup rules from:
    01_Investing_scanning_for_Swing_Trading_v2.py

No formulas or trading rules have been modified. This module wraps the existing
Flattrade NorenApi integration and technical engine into clean, single-stock
functions with safe error handling for Streamlit.
"""

import os
import time
import json
import logging
import threading
from collections import deque
from configparser import ConfigParser
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

try:
    from NorenRestApiPy_Flattrade.NorenApi import NorenApi
    FLATTRADE_LIB_AVAILABLE = True
except ImportError:
    NorenApi = None
    FLATTRADE_LIB_AVAILABLE = False


# -------------------------------------------------
# 1. CONFIGURATION & RATE LIMITER
# -------------------------------------------------
MAX_REQUESTS_PER_SECOND = 8
MAX_REQUESTS_PER_MINUTE = 110  # Safety buffer below Flattrade's 110/min limit

NEW_HOST = "https://piconnect.flattrade.in/PiConnectAPI/"
NEW_WEBSOCKET = "wss://piconnect.flattrade.in/PiConnectWSAPI/"
NSE_MASTER_URL = "https://flattrade.s3.ap-south-1.amazonaws.com/scripmaster/NSE_Equity.csv"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CONFIG_PATH = os.path.join(BASE_DIR, "config.ini")
DEFAULT_TOKEN_PATH = os.path.join(BASE_DIR, "flattrade_session_token.txt")

PLACEHOLDER_VALUES = {
    "",
    "YOUR_FLATTRADE_USER_ID",
    "YOUR_FLATTRADE_PASSWORD",
    "PASTE_YOUR_DAILY_SESSION_TOKEN_HERE",
}

logging.basicConfig(level=logging.ERROR)


class TechnicalAnalysisError(Exception):
    """Custom exception for user-friendly technical analysis errors."""


class DualRateLimiter:
    """Thread-safe sliding-window rate limiter for per-second and per-minute caps."""

    def __init__(self, max_per_sec, max_per_min):
        self.max_per_sec = max_per_sec
        self.max_per_min = max_per_min
        self.sec_calls = deque()
        self.min_calls = deque()
        self.lock = threading.Lock()

    def wait(self):
        while True:
            with self.lock:
                now = time.monotonic()

                while self.sec_calls and now - self.sec_calls[0] >= 1.0:
                    self.sec_calls.popleft()
                while self.min_calls and now - self.min_calls[0] >= 60.0:
                    self.min_calls.popleft()

                if len(self.sec_calls) < self.max_per_sec and len(self.min_calls) < self.max_per_min:
                    self.sec_calls.append(now)
                    self.min_calls.append(now)
                    return

                wait_sec = (1.0 - (now - self.sec_calls[0])) if len(self.sec_calls) >= self.max_per_sec else 0.0
                wait_min = (60.0 - (now - self.min_calls[0])) if len(self.min_calls) >= self.max_per_min else 0.0
                sleep_time = max(wait_sec, wait_min, 0.05)

            time.sleep(sleep_time)


rate_limiter = DualRateLimiter(MAX_REQUESTS_PER_SECOND, MAX_REQUESTS_PER_MINUTE)


# -------------------------------------------------
# 2. FLATTRADE CLIENT & CREDENTIAL HANDLING
# -------------------------------------------------
if FLATTRADE_LIB_AVAILABLE:
    class FlattradeApiPy(NorenApi):
        def __init__(self):
            super().__init__(host=NEW_HOST, websocket=NEW_WEBSOCKET)
else:
    FlattradeApiPy = None


def load_credentials(config_path=DEFAULT_CONFIG_PATH, token_path=DEFAULT_TOKEN_PATH):
    """
    Safely load Flattrade credentials from config.ini and flattrade_session_token.txt.
    Never logs or returns credential values in error messages.
    """
    if not os.path.exists(config_path):
        raise TechnicalAnalysisError(
            "Missing 'config.ini'. Please place your Flattrade config.ini file in the project folder."
        )

    if not os.path.exists(token_path):
        raise TechnicalAnalysisError(
            "Missing 'flattrade_session_token.txt'. Please save your active Flattrade session token in the project folder."
        )

    config = ConfigParser()
    try:
        config.read(config_path)
    except Exception as exc:
        raise TechnicalAnalysisError(f"Could not read 'config.ini': {exc}") from exc

    if not config.has_section("Flattrade_APP_m"):
        raise TechnicalAnalysisError(
            "Section [Flattrade_APP_m] was not found in 'config.ini'."
        )

    user = config.get("Flattrade_APP_m", "user", fallback="").strip()
    pwd = config.get("Flattrade_APP_m", "pwd", fallback="").strip()

    if user in PLACEHOLDER_VALUES or pwd in PLACEHOLDER_VALUES:
        raise TechnicalAnalysisError(
            "Flattrade credentials in 'config.ini' are missing or still set to placeholder values."
        )

    try:
        with open(token_path, "r", encoding="utf-8") as f:
            token = f.read().strip()
    except Exception as exc:
        raise TechnicalAnalysisError(f"Could not read 'flattrade_session_token.txt': {exc}") from exc

    if token in PLACEHOLDER_VALUES:
        raise TechnicalAnalysisError(
            "Flattrade session token in 'flattrade_session_token.txt' is missing or still set to a placeholder."
        )

    return {"user": user, "pwd": pwd, "token": token}


def create_authenticated_api(config_path=DEFAULT_CONFIG_PATH, token_path=DEFAULT_TOKEN_PATH):
    """Create and validate a Flattrade API session."""
    if not FLATTRADE_LIB_AVAILABLE:
        raise TechnicalAnalysisError(
            "Flattrade API package 'NorenRestApiPy_Flattrade' is not installed. "
            "Please install it in your Python environment."
        )

    creds = load_credentials(config_path=config_path, token_path=token_path)

    try:
        api = FlattradeApiPy()
        api.set_session(creds["user"], creds["pwd"], creds["token"])
        limits = api.get_limits()
    except Exception as exc:
        raise TechnicalAnalysisError(
            f"Unable to connect to Flattrade API. Please check your internet connection and try again. ({type(exc).__name__})"
        ) from exc

    if not limits or not isinstance(limits, dict) or limits.get("stat") != "Ok":
        err_msg = limits.get("emsg", "Session expired or invalid") if isinstance(limits, dict) else "No response from Flattrade"
        raise TechnicalAnalysisError(
            f"Flattrade session is invalid or expired ({err_msg}). "
            "Please regenerate your daily token in 'flattrade_session_token.txt'."
        )

    return api


def check_flattrade_status(config_path=DEFAULT_CONFIG_PATH, token_path=DEFAULT_TOKEN_PATH):
    """
    Lightweight status check for the main dashboard banner.
    Returns (is_ok: bool, message: str) without exposing any secrets.
    """
    try:
        create_authenticated_api(config_path=config_path, token_path=token_path)
        return True, "Connected (Flattrade Session Active)"
    except TechnicalAnalysisError as exc:
        return False, str(exc)


# -------------------------------------------------
# 3. FAST O(1) NSE EQUITY MASTER DICTIONARY
# -------------------------------------------------
def build_nse_equity_map():
    """Download and index the latest NSE Equity Master from Flattrade."""
    try:
        master = pd.read_csv(NSE_MASTER_URL, dtype=str)
    except Exception as exc:
        raise TechnicalAnalysisError(
            f"Failed to download NSE Equity Master list from Flattrade: {exc}"
        ) from exc

    master.columns = master.columns.str.strip().str.lower()

    required_cols = ["exchange", "token", "symbol", "tradingsymbol", "instrument"]
    missing_cols = [c for c in required_cols if c not in master.columns]
    if missing_cols:
        raise TechnicalAnalysisError(
            f"NSE Equity Master format changed; missing columns: {', '.join(missing_cols)}"
        )

    for col in required_cols:
        master[col] = master[col].fillna("").astype(str).str.strip().str.upper()

    nse_df = master[master["exchange"] == "NSE"].drop_duplicates(subset=["token"])

    # Prioritize EQ first, then fall back to BE / BZ / SM / ST
    equity_map = {}
    for inst_filter in [nse_df["instrument"] == "EQ", nse_df["instrument"].isin(["BE", "BZ", "SM", "ST"])]:
        subset = nse_df[inst_filter]
        for row in subset.itertuples(index=False):
            val = (row.token, row.tradingsymbol)
            equity_map.setdefault(row.symbol, val)
            equity_map.setdefault(row.tradingsymbol, val)

    return equity_map


# -------------------------------------------------
# 4. FLATTRADE HISTORICAL DATA FETCHERS (RATE-LIMITED)
# -------------------------------------------------
def fetch_intraday_df(api, token, start_ts, interval_min, retries=2):
    for attempt in range(retries + 1):
        try:
            rate_limiter.wait()
            ret = api.get_time_price_series(
                exchange="NSE",
                token=token,
                starttime=start_ts,
                interval=interval_min,
            )
            if not ret or not isinstance(ret, list):
                return pd.DataFrame()

            df = pd.DataFrame(ret)
            df.rename(columns={
                "time": "datetime", "into": "open", "inth": "high",
                "intl": "low", "intc": "close",
            }, inplace=True)

            for col in ["open", "high", "low", "close"]:
                df[col] = pd.to_numeric(df[col], errors="coerce")

            df["datetime"] = pd.to_datetime(df["datetime"], format="%d-%m-%Y %H:%M:%S", errors="coerce")
            df.dropna(subset=["datetime", "high", "low", "close"], inplace=True)
            df = df[(df["high"] > 0) & (df["low"] > 0) & (df["close"] > 0)]
            df.sort_values("datetime", inplace=True)
            df.set_index("datetime", inplace=True)
            return df
        except Exception:
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
    return pd.DataFrame()


def fetch_daily_df(api, tradingsymbol, start_ts_str, end_ts_str, retries=2):
    for attempt in range(retries + 1):
        try:
            rate_limiter.wait()
            ret = api.get_daily_price_series(
                exchange="NSE",
                tradingsymbol=tradingsymbol,
                startdate=start_ts_str,
                enddate=end_ts_str,
            )
            if not ret or not isinstance(ret, list):
                return pd.DataFrame()

            parsed = [json.loads(item) if isinstance(item, str) else item for item in ret]
            df = pd.DataFrame(parsed)
            df.rename(columns={
                "time": "datetime", "into": "open", "inth": "high",
                "intl": "low", "intc": "close",
            }, inplace=True)

            for col in ["open", "high", "low", "close"]:
                df[col] = pd.to_numeric(df[col], errors="coerce")

            df["datetime"] = pd.to_datetime(df["datetime"], format="%d-%b-%Y", errors="coerce")
            df.dropna(subset=["datetime", "high", "low", "close"], inplace=True)
            df = df[(df["high"] > 0) & (df["low"] > 0) & (df["close"] > 0)]
            df.sort_values("datetime", inplace=True)
            df.set_index("datetime", inplace=True)
            return df
        except Exception:
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
    return pd.DataFrame()


def resample_ohlc(df, rule):
    if df.empty:
        return pd.DataFrame()
    try:
        resampled = df.resample(rule)
    except ValueError:
        # Fallback for older pandas versions where 'ME' is 'M'
        fallback_rule = "M" if rule == "ME" else rule
        resampled = df.resample(fallback_rule)

    return resampled.agg({
        "open": "first",
        "high": "max",
        "low": "min",
        "close": "last",
    }).dropna()


def merge_intraday_to_daily(df_1d, df_15m):
    """Inserts any trading day present in 15m data (e.g., Saturday/Sunday/Live) that is missing from df_1d."""
    if df_15m.empty:
        return df_1d

    intraday_daily = df_15m.resample("D").agg({
        "open": "first",
        "high": "max",
        "low": "min",
        "close": "last",
    }).dropna()

    if intraday_daily.empty:
        return df_1d

    if df_1d.empty:
        return intraday_daily

    # Find ALL dates in intraday_daily that are missing from df_1d
    existing_dates = set(df_1d.index.normalize())
    missing_days = intraday_daily[~intraday_daily.index.normalize().isin(existing_dates)]

    if not missing_days.empty:
        df_1d = pd.concat([df_1d, missing_days]).sort_index()

    return df_1d


# -------------------------------------------------
# 5. CORE MATHEMATICAL INDICATORS (EXACT EXISTING LOGIC)
# -------------------------------------------------
def calc_sma(cl, period):
    if len(cl) < period:
        return cl[-1]
    return float(np.mean(cl[-period:]))


def calc_ema(cl, period):
    if len(cl) < period:
        return cl[-1]
    ema = float(np.mean(cl[:period]))
    k = 2.0 / (period + 1.0)
    for price in cl[period:]:
        ema = (price - ema) * k + ema
    return ema


def calc_rsi(cl, period=14):
    if len(cl) <= period:
        return 50.0
    deltas = np.diff(cl)
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)

    avg_gain = float(np.mean(gains[:period]))
    avg_loss = float(np.mean(losses[:period]))

    for i in range(period, len(deltas)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss == 0:
        return 100.0
    return 100.0 - (100.0 / (1.0 + (avg_gain / avg_loss)))


def calc_atr(hi, lo, cl, period=14):
    if len(cl) <= period:
        return 0.0
    tr = np.maximum(
        hi[1:] - lo[1:],
        np.maximum(np.abs(hi[1:] - cl[:-1]), np.abs(lo[1:] - cl[:-1])),
    )
    atr = float(np.mean(tr[:period]))
    for val in tr[period:]:
        atr = (atr * (period - 1) + val) / period
    return atr


def calc_adx(hi, lo, cl, period=14):
    if len(cl) < period * 2 + 1:
        return 0.0, 0.0, 0.0

    tr = np.maximum(
        hi[1:] - lo[1:],
        np.maximum(np.abs(hi[1:] - cl[:-1]), np.abs(lo[1:] - cl[:-1])),
    )
    up_move = hi[1:] - hi[:-1]
    down_move = lo[:-1] - lo[1:]

    p_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    m_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)

    sm_tr = float(np.mean(tr[:period]))
    sm_pdm = float(np.mean(p_dm[:period]))
    sm_mdm = float(np.mean(m_dm[:period]))

    dx_list = []
    plus_di, minus_di = 0.0, 0.0

    for i in range(period - 1, len(tr)):
        if i > period - 1:
            sm_tr = (sm_tr * (period - 1) + tr[i]) / period
            sm_pdm = (sm_pdm * (period - 1) + p_dm[i]) / period
            sm_mdm = (sm_mdm * (period - 1) + m_dm[i]) / period

        if sm_tr > 0:
            plus_di = 100.0 * sm_pdm / sm_tr
            minus_di = 100.0 * sm_mdm / sm_tr
        else:
            plus_di, minus_di = 0.0, 0.0

        dx = (100.0 * abs(plus_di - minus_di) / (plus_di + minus_di)) if (plus_di + minus_di) > 0 else 0.0
        dx_list.append(dx)

    if len(dx_list) < period:
        return 0.0, plus_di, minus_di

    adx = float(np.mean(dx_list[:period]))
    for val in dx_list[period:]:
        adx = (adx * (period - 1) + val) / period

    return adx, plus_di, minus_di


def calc_cci(hi, lo, cl, period=14):
    if len(cl) < period:
        return 0.0
    tp = (hi[-period:] + lo[-period:] + cl[-period:]) / 3.0
    sma_tp = float(np.mean(tp))
    mean_dev = float(np.mean(np.abs(tp - sma_tp)))
    return 0.0 if mean_dev == 0 else (tp[-1] - sma_tp) / (0.015 * mean_dev)


def calc_stoch_k(hi, lo, cl, period=14):
    if len(cl) < period:
        return 50.0
    hh, ll = float(np.max(hi[-period:])), float(np.min(lo[-period:]))
    return 50.0 if hh == ll else ((cl[-1] - ll) / (hh - ll)) * 100.0


def calc_williams_r(hi, lo, cl, period=14):
    if len(cl) < period:
        return -50.0
    hh, ll = float(np.max(hi[-period:])), float(np.min(lo[-period:]))
    return -50.0 if hh == ll else ((hh - cl[-1]) / (hh - ll)) * -100.0


def calc_highs_lows(hi, lo, cl, period=14):
    if len(cl) < period:
        return 0.0
    mid_p = (float(np.mean(hi[-period:])) + float(np.mean(lo[-period:]))) / 2.0
    return float(cl[-1]) - mid_p


# -------------------------------------------------
# 6. INVESTING.COM MULTI-TIMEFRAME ENGINE & SETUPS
# -------------------------------------------------
def evaluate_investing_signal(df):
    metrics = {
        "signal": "Neutral", "last_price": 0.0, "ma50": 0.0, "ma200": 0.0,
        "adx": 0.0, "atr": 0.0, "bull_bear": 0.0, "cci": 0.0, "rsi": 0.0,
    }
    if df.empty or len(df) < 15:
        return metrics

    hi = df["high"].to_numpy(dtype=float)
    lo = df["low"].to_numpy(dtype=float)
    cl = df["close"].to_numpy(dtype=float)
    n = len(cl)
    curr_p = cl[-1]
    metrics["last_price"] = curr_p

    # Group 1: Moving Averages (5, 10, 20, 50, 100, 200 - SMA & EMA)
    ma_buy, ma_sell = 0, 0
    for p in [5, 10, 20, 50, 100, 200]:
        if n >= p:
            sma_val = calc_sma(cl, p)
            ema_val = calc_ema(cl, p)
            if p == 50:
                metrics["ma50"] = sma_val
            if p == 200:
                metrics["ma200"] = sma_val

            if curr_p > sma_val:
                ma_buy += 1
            elif curr_p < sma_val:
                ma_sell += 1

            if curr_p > ema_val:
                ma_buy += 1
            elif curr_p < ema_val:
                ma_sell += 1

    if metrics["ma50"] == 0 and n >= 50:
        metrics["ma50"] = calc_sma(cl, 50)
    if metrics["ma200"] == 0:
        metrics["ma200"] = calc_sma(cl, min(n, 200))

    # Group 2: Technical Oscillators
    osc_buy, osc_sell = 0, 0

    rsi_val = calc_rsi(cl, 14)
    metrics["rsi"] = rsi_val
    if 50 < rsi_val < 70:
        osc_buy += 1
    elif 30 < rsi_val < 50:
        osc_sell += 1

    stoch_k = calc_stoch_k(hi, lo, cl, 14)
    if 50 < stoch_k < 80:
        osc_buy += 1
    elif 20 < stoch_k < 50:
        osc_sell += 1

    cci_val = calc_cci(hi, lo, cl, 14)
    metrics["cci"] = cci_val
    if cci_val > 0:
        osc_buy += 1
    elif cci_val < 0:
        osc_sell += 1

    adx_val, p_di, m_di = calc_adx(hi, lo, cl, 14)
    metrics["adx"] = adx_val
    if adx_val > 20:
        if p_di > m_di:
            osc_buy += 1
        elif m_di > p_di:
            osc_sell += 1

    metrics["atr"] = calc_atr(hi, lo, cl, 14)

    ema13 = calc_ema(cl, 13)
    bb_val = (hi[-1] - ema13) + (lo[-1] - ema13)
    metrics["bull_bear"] = bb_val
    if bb_val > 0:
        osc_buy += 1
    elif bb_val < 0:
        osc_sell += 1

    if n >= 26:
        macd_val = calc_ema(cl, 12) - calc_ema(cl, 26)
        if macd_val > 0:
            osc_buy += 1
        elif macd_val < 0:
            osc_sell += 1

    will_r = calc_williams_r(hi, lo, cl, 14)
    if -50 < will_r < -20:
        osc_buy += 1
    elif -80 < will_r < -50:
        osc_sell += 1

    if n > 14:
        roc_val = ((curr_p - cl[-15]) / cl[-15]) * 100.0
        if roc_val > 0:
            osc_buy += 1
        elif roc_val < 0:
            osc_sell += 1

    hl_val = calc_highs_lows(hi, lo, cl, 14)
    if hl_val > 0:
        osc_buy += 1
    elif hl_val < 0:
        osc_sell += 1

    total_buy = ma_buy + osc_buy
    total_sell = ma_sell + osc_sell
    total_active = total_buy + total_sell

    if total_active == 0:
        return metrics

    net_score = (total_buy - total_sell) / total_active
    if net_score >= 0.5:
        metrics["signal"] = "Strong Buy"
    elif net_score >= 0.15:
        metrics["signal"] = "Buy"
    elif net_score <= -0.5:
        metrics["signal"] = "Strong Sell"
    elif net_score <= -0.15:
        metrics["signal"] = "Sell"
    else:
        metrics["signal"] = "Neutral"

    return metrics


def get_gfs_setup(rsi_mo, rsi_wk, rsi_dy):
    if (35 <= rsi_dy <= 42) and (rsi_wk >= 60) and (rsi_mo >= 60):
        return "Bullish GFS"
    elif (58 <= rsi_dy <= 62) and (rsi_wk <= 40) and (rsi_mo <= 40):
        return "Bearish GFS"
    return ""


def analyze_n_pattern(df):
    """
    Daily Continuous Line (N-Pattern) & Last Station Stop-Loss:
    - Ignores Inside candles (high <= ref_high and low >= ref_low)
    - Ignores Outside candles (high > ref_high and low < ref_low)
    - Buy Point: Break above last confirmed swing high (Positive N)
    - Stop Loss: Most recent confirmed swing low (Last Station)
    """
    empty_res = {
        "n_trend": "NEUTRAL",
        "fresh_buy": "",
        "buy_point": "",
        "stop_loss": "",
    }
    if df.empty or len(df) < 10:
        return empty_res

    hi = df["high"].to_numpy(dtype=float)
    lo = df["low"].to_numpy(dtype=float)

    ref_high = hi[0]
    ref_low = lo[0]

    direction = 0  # 1 = up, -1 = down
    curr_swing_high = ref_high
    curr_swing_low = ref_low

    last_confirmed_high = None
    last_confirmed_low = None

    trend = "NEUTRAL"
    buy_triggered_today = False

    for i in range(1, len(hi)):
        h = hi[i]
        l = lo[i]
        buy_triggered_today = False

        # Skip Inside Candle
        if h <= ref_high and l >= ref_low:
            continue

        # Skip Outside Candle
        if h > ref_high and l < ref_low:
            continue

        # Higher High -> Upward move
        if h > ref_high:
            if direction == -1:
                last_confirmed_low = curr_swing_low
                curr_swing_high = h
            else:
                curr_swing_high = max(curr_swing_high, h)
            direction = 1
            ref_high, ref_low = h, l

        # Lower Low -> Downward move
        elif l < ref_low:
            if direction == 1:
                last_confirmed_high = curr_swing_high
                curr_swing_low = l
            else:
                curr_swing_low = min(curr_swing_low, l)
            direction = -1
            ref_high, ref_low = h, l

        # Trend Confirmation (no candle close required)
        if last_confirmed_high is not None and h > last_confirmed_high:
            if trend != "UPTREND":
                buy_triggered_today = True
            trend = "UPTREND"
        elif last_confirmed_low is not None and l < last_confirmed_low:
            trend = "DOWNTREND"

    return {
        "n_trend": trend,
        "fresh_buy": "Yes" if buy_triggered_today else "",
        "buy_point": round(last_confirmed_high, 2) if last_confirmed_high is not None else "",
        "stop_loss": round(last_confirmed_low, 2) if last_confirmed_low is not None else "",
    }


def analyze_mtf2_swing_setup(df_1wk, df_1h):
    """
    MTF 2.0 Swing Trading Setup (Weekly Liquidity Sweep + 1H Structure Break):
    - Candle 1 (prev week) & Candle 2 (latest week) on Weekly timeframe.
    - Valid Bullish: C2 sweeps below C1 low (not above C1 high) & closes inside C1 range.
    - Valid Bearish: C2 sweeps above C1 high (not below C1 low) & closes inside C1 range.
    - 1H Entry: First prior swing high (long) / swing low (short) to the left of the sweep extreme.
    """
    empty_res = {
        "mtf2_setup": "",
        "mtf2_status": "",
        "mtf2_entry": "",
        "mtf2_sl": "",
        "mtf2_t1": "",
        "mtf2_t2": "",
        "mtf2_rr": "",
    }
    if df_1wk.empty or len(df_1wk) < 2 or df_1h.empty or len(df_1h) < 10:
        return empty_res

    c1 = df_1wk.iloc[-2]
    c2 = df_1wk.iloc[-1]
    c1_high, c1_low = float(c1["high"]), float(c1["low"])
    c2_high, c2_low, c2_close = float(c2["high"]), float(c2["low"]), float(c2["close"])

    closed_inside = (c1_low <= c2_close <= c1_high)
    swept_low = (c2_low < c1_low) and (c2_high <= c1_high) and closed_inside
    swept_high = (c2_high > c1_high) and (c2_low >= c1_low) and closed_inside

    if not swept_low and not swept_high:
        return empty_res

    # Isolate 1H candles belonging to Candle 2's week (after C1 Sunday end date)
    week2_1h = df_1h[(df_1h.index > c1.name) & (df_1h.index <= c2.name)]
    if week2_1h.empty:
        return empty_res

    wk_range = c1_high - c1_low
    curr_price = float(df_1h["close"].iloc[-1])

    if swept_low:
        setup_name = "Bullish MTF 2.0"
        extreme_ts = week2_1h["low"].idxmin()
        sl = float(week2_1h.loc[extreme_ts, "low"])
        t1 = c1_high
        t2 = c1_low + 1.618 * wk_range

        # Find first prior 1H swing high to the left of the sweep low
        left_1h = df_1h[df_1h.index < extreme_ts]
        hi_arr = left_1h["high"].to_numpy(dtype=float)
        swing_highs = [
            (i, hi_arr[i]) for i in range(1, len(hi_arr) - 1)
            if hi_arr[i] >= hi_arr[i - 1] and hi_arr[i] >= hi_arr[i + 1]
        ]

        if swing_highs:
            # If two swing highs are within 5 bars of each other, pick the higher one
            last_idx, entry_level = swing_highs[-1]
            if len(swing_highs) >= 2 and (last_idx - swing_highs[-2][0]) <= 5:
                entry_level = max(entry_level, swing_highs[-2][1])
        elif len(hi_arr) > 0:
            entry_level = float(np.max(hi_arr[-5:]))
        else:
            return empty_res

        # Check if 1H breakout already occurred after the sweep low
        after_1h = df_1h[df_1h.index > extreme_ts]
        broke_out = bool((after_1h["close"] > entry_level).any()) if not after_1h.empty else False

        if broke_out:
            status = "T1 Achieved" if curr_price >= t1 else "Breakout Triggered"
        else:
            status = "Wait for 1H Breakout"

        risk = entry_level - sl
        reward = t1 - entry_level
        rr = round(reward / risk, 2) if risk > 0 else ""

    else:  # swept_high
        setup_name = "Bearish MTF 2.0"
        extreme_ts = week2_1h["high"].idxmax()
        sl = float(week2_1h.loc[extreme_ts, "high"])
        t1 = c1_low
        t2 = c1_high - 1.618 * wk_range

        # Find first prior 1H swing low to the left of the sweep high
        left_1h = df_1h[df_1h.index < extreme_ts]
        lo_arr = left_1h["low"].to_numpy(dtype=float)
        swing_lows = [
            (i, lo_arr[i]) for i in range(1, len(lo_arr) - 1)
            if lo_arr[i] <= lo_arr[i - 1] and lo_arr[i] <= lo_arr[i + 1]
        ]

        if swing_lows:
            # If two swing lows are within 5 bars of each other, pick the lower one
            last_idx, entry_level = swing_lows[-1]
            if len(swing_lows) >= 2 and (last_idx - swing_lows[-2][0]) <= 5:
                entry_level = min(entry_level, swing_lows[-2][1])
        elif len(lo_arr) > 0:
            entry_level = float(np.min(lo_arr[-5:]))
        else:
            return empty_res

        # Check if 1H breakdown already occurred after the sweep high
        after_1h = df_1h[df_1h.index > extreme_ts]
        broke_down = bool((after_1h["close"] < entry_level).any()) if not after_1h.empty else False

        if broke_down:
            status = "T1 Achieved" if curr_price <= t1 else "Breakdown Triggered"
        else:
            status = "Wait for 1H Breakdown"

        risk = sl - entry_level
        reward = entry_level - t1
        rr = round(reward / risk, 2) if risk > 0 else ""

    return {
        "mtf2_setup": setup_name,
        "mtf2_status": status,
        "mtf2_entry": round(entry_level, 2),
        "mtf2_sl": round(sl, 2),
        "mtf2_t1": round(t1, 2),
        "mtf2_t2": round(t2, 2),
        "mtf2_rr": rr,
    }


# -------------------------------------------------
# 7. SINGLE-STOCK STREAMLIT ENTRYPOINT
# -------------------------------------------------
def compute_technical_from_dataframes(symbol, df_15m, df_1d):
    """
    Compute all technical indicators and setups from already-fetched 15m and Daily DataFrames.
    Useful both for live Flattrade runs and deterministic unit testing.
    """
    if df_1d.empty and df_15m.empty:
        raise TechnicalAnalysisError(
            f"No historical price data returned by Flattrade for '{symbol}'."
        )

    res_15m = evaluate_investing_signal(df_15m)

    df_1h = resample_ohlc(df_15m, "60min")
    res_1h = evaluate_investing_signal(df_1h)

    df_1d_merged = merge_intraday_to_daily(df_1d, df_15m)
    if df_1d_merged.empty or len(df_1d_merged) < 15:
        raise TechnicalAnalysisError(
            f"Insufficient daily historical data for '{symbol}' to calculate technical indicators "
            f"(received {len(df_1d_merged)} candles, minimum 15 required)."
        )

    res_1d = evaluate_investing_signal(df_1d_merged)
    n_res = analyze_n_pattern(df_1d_merged)

    df_1wk = resample_ohlc(df_1d_merged, "W-SUN")
    res_1wk = evaluate_investing_signal(df_1wk)
    mtf2_res = analyze_mtf2_swing_setup(df_1wk, df_1h)

    df_1mo = resample_ohlc(df_1d_merged, "ME")
    res_1mo = evaluate_investing_signal(df_1mo)

    rsi_mo = round(res_1mo["rsi"], 2)
    rsi_wk = round(res_1wk["rsi"], 2)
    rsi_dy = round(res_1d["rsi"], 2)

    warnings = []
    if df_15m.empty:
        warnings.append("15-Minute and Hourly intraday data were unavailable; intraday signals defaulted to Neutral.")
    if len(df_1d_merged) < 200:
        warnings.append(f"Only {len(df_1d_merged)} daily candles available; 200-day MA uses available history.")

    # Prepare recent daily OHLC + moving averages for optional Plotly chart
    chart_df = df_1d_merged.copy()
    chart_df["MA50"] = chart_df["close"].rolling(window=50, min_periods=1).mean()
    chart_df["MA200"] = chart_df["close"].rolling(window=200, min_periods=1).mean()
    chart_df = chart_df.tail(180)

    return {
        "Symbol": symbol.upper(),
        "15 Minutes": res_15m["signal"],
        "Hourly": res_1h["signal"],
        "Daily": res_1d["signal"],
        "Weekly": res_1wk["signal"],
        "Monthly": res_1mo["signal"],
        "Monthly RSI": rsi_mo,
        "Weekly RSI": rsi_wk,
        "Daily RSI": rsi_dy,
        "N-Pattern Trend": n_res["n_trend"],
        "N-Pattern Fresh Buy": n_res["fresh_buy"],
        "N-Pattern Buy Point": n_res["buy_point"],
        "N-Pattern Stop Loss": n_res["stop_loss"],
        "GFS Setup": get_gfs_setup(rsi_mo, rsi_wk, rsi_dy),
        "MTF2.0 Setup": mtf2_res["mtf2_setup"],
        "MTF2.0 Status": mtf2_res["mtf2_status"],
        "MTF2.0 Entry (1H)": mtf2_res["mtf2_entry"],
        "MTF2.0 SL": mtf2_res["mtf2_sl"],
        "MTF2.0 T1 (Wk)": mtf2_res["mtf2_t1"],
        "MTF2.0 T2 (161%)": mtf2_res["mtf2_t2"],
        "MTF2.0 R:R (T1)": mtf2_res["mtf2_rr"],
        "Last Trade Price": round(res_1d["last_price"], 2),
        "50 Day Moving Avg": round(res_1d["ma50"], 2),
        "200 Day Moving Avg": round(res_1d["ma200"], 2),
        "ADX (14d)": round(res_1d["adx"], 2),
        "ATR (14d)": round(res_1d["atr"], 2),
        "Bull / Bear (13d)": round(res_1d["bull_bear"], 2),
        "CCI (14d)": round(res_1d["cci"], 2),
        "Warnings": warnings,
        "Chart_DF": chart_df,
    }


def run_technical_analysis(symbol, equity_map=None, config_path=DEFAULT_CONFIG_PATH, token_path=DEFAULT_TOKEN_PATH):
    """
    End-to-end single-stock technical analysis using Flattrade API.
    Returns a dictionary of all technical metrics or raises TechnicalAnalysisError.
    """
    clean_symbol = str(symbol or "").strip().upper()
    if not clean_symbol or " " in clean_symbol:
        raise TechnicalAnalysisError(
            "Please enter a valid single NSE stock symbol (for example: RELIANCE, TCS, INFY)."
        )

    api = create_authenticated_api(config_path=config_path, token_path=token_path)

    if equity_map is None:
        equity_map = build_nse_equity_map()

    base_sym = clean_symbol[:-3] if clean_symbol.endswith("-EQ") else clean_symbol
    details = equity_map.get(base_sym) or equity_map.get(clean_symbol)
    if not details:
        raise TechnicalAnalysisError(
            f"Stock symbol '{clean_symbol}' was not found in the NSE Equity Master list. "
            "Please check the spelling (e.g., RELIANCE, TCS, HDFCBANK)."
        )

    token, tradingsymbol = details

    now = datetime.now()
    start_15m = int((now - timedelta(days=50)).timestamp())
    start_1d = str(int((now - timedelta(days=365 * 10)).timestamp()))
    end_1d = str(int(now.timestamp()))

    # API Call 1: 15-Minute data -> Resampled locally to Hourly (60min)
    df_15m = fetch_intraday_df(api, token, start_15m, 15)

    # API Call 2: Daily data -> Merged with intraday and resampled to Weekly/Monthly
    df_1d = fetch_daily_df(api, tradingsymbol, start_1d, end_1d)

    result = compute_technical_from_dataframes(base_sym, df_15m, df_1d)
    result["TradingSymbol"] = tradingsymbol
    return result
