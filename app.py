"""
app.py
======
Main Streamlit application for "My Stock Research Dashboard".

Run locally using:
    streamlit run app.py
"""

from datetime import datetime

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from fundamental_analysis import FundamentalAnalysisError, analyze_stock
from technical_analysis import (
    TechnicalAnalysisError,
    build_nse_equity_map,
    check_flattrade_status,
    run_technical_analysis,
)

# -------------------------------------------------
# 1. PAGE CONFIG & DARK FINANCIAL THEME
# -------------------------------------------------
st.set_page_config(
    page_title="My Stock Research Dashboard",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
)

DARK_THEME_CSS = """
<style>
    /* Global Dark Theme */
    .stApp {
        background-color: #0B1120;
        color: #E2E8F0;
    }
    section[data-testid="stSidebar"] {
        background-color: #0F172A;
        border-right: 1px solid #1E293B;
    }
    h1, h2, h3, h4 {
        color: #F8FAFC !important;
        font-weight: 600 !important;
    }

    /* KPI Card Styling */
    .kpi-card {
        background-color: #111827;
        border: 1px solid #1F2937;
        border-radius: 10px;
        padding: 16px 18px;
        margin-bottom: 12px;
    }
    .kpi-label {
        font-size: 0.80rem;
        color: #94A3B8;
        text-transform: uppercase;
        letter-spacing: 0.05em;
        margin-bottom: 6px;
    }
    .kpi-value {
        font-size: 1.45rem;
        font-weight: 700;
        color: #F8FAFC;
        line-height: 1.25;
    }
    .kpi-sub {
        font-size: 0.80rem;
        color: #94A3B8;
        margin-top: 4px;
    }

    /* Semantic Colours */
    .text-bull { color: #22C55E !important; }
    .text-bear { color: #EF4444 !important; }
    .text-neutral { color: #F59E0B !important; }
    .text-muted { color: #94A3B8 !important; }

    /* Status Badges */
    .badge {
        display: inline-block;
        padding: 4px 10px;
        border-radius: 999px;
        font-size: 0.82rem;
        font-weight: 600;
    }
    .badge-bull {
        background-color: rgba(34, 197, 94, 0.16);
        color: #22C55E;
        border: 1px solid rgba(34, 197, 94, 0.35);
    }
    .badge-bear {
        background-color: rgba(239, 68, 68, 0.16);
        color: #EF4444;
        border: 1px solid rgba(239, 68, 68, 0.35);
    }
    .badge-neutral {
        background-color: rgba(245, 158, 11, 0.16);
        color: #F59E0B;
        border: 1px solid rgba(245, 158, 11, 0.35);
    }
    .badge-muted {
        background-color: rgba(148, 163, 184, 0.14);
        color: #CBD5E1;
        border: 1px solid rgba(148, 163, 184, 0.30);
    }

    /* Summary Panel */
    .summary-box {
        background-color: #111827;
        border: 1px solid #1F2937;
        border-left: 4px solid #38BDF8;
        border-radius: 10px;
        padding: 18px 20px;
        margin-top: 12px;
        color: #E2E8F0;
        line-height: 1.65;
    }

    /* Tabs */
    .stTabs [data-baseweb="tab-list"] {
        gap: 8px;
        background-color: #0F172A;
        padding: 6px;
        border-radius: 10px;
        border: 1px solid #1E293B;
    }
    .stTabs [data-baseweb="tab"] {
        color: #CBD5E1;
        border-radius: 8px;
        padding: 8px 18px;
        font-weight: 600;
    }
    .stTabs [aria-selected="true"] {
        background-color: #1E293B !important;
        color: #F8FAFC !important;
    }
</style>
"""
st.markdown(DARK_THEME_CSS, unsafe_allow_html=True)


# -------------------------------------------------
# 2. CACHED DATA HELPERS
# -------------------------------------------------
@st.cache_data(ttl=3600, show_spinner=False)
def get_cached_nse_equity_map():
    """Cache the NSE Equity Master for 1 hour to keep lookups fast."""
    return build_nse_equity_map()


# -------------------------------------------------
# 3. FORMATTING & STYLING HELPERS
# -------------------------------------------------
EXAMPLE_SYMBOLS = ["RELIANCE", "TCS", "INFY", "HDFCBANK", "ICICIBANK", "SBIN"]


def signal_tone(value):
    """Map technical/fundamental text values to 'bull', 'bear', 'neutral', or 'muted'."""
    text = str(value or "").strip().lower()
    if any(k in text for k in ["strong buy", "buy", "uptrend", "bullish", "strong", "pass", "triggered", "achieved"]):
        if "breakdown" in text or "bearish" in text or "sell" in text:
            return "bear"
        return "bull"
    if any(k in text for k in ["strong sell", "sell", "downtrend", "bearish", "low", "fail", "breakdown"]):
        return "bear"
    if any(k in text for k in ["neutral", "medium", "wait"]):
        return "neutral"
    return "muted"


def render_kpi_card(label, value, subtext="", tone=None):
    tone_class = {
        "bull": "text-bull",
        "bear": "text-bear",
        "neutral": "text-neutral",
        "muted": "text-muted",
    }.get(tone, "")
    sub_html = f'<div class="kpi-sub">{subtext}</div>' if subtext else ""
    st.markdown(
        f"""
        <div class="kpi-card">
            <div class="kpi-label">{label}</div>
            <div class="kpi-value {tone_class}">{value}</div>
            {sub_html}
        </div>
        """,
        unsafe_allow_html=True,
    )


def format_price(val):
    if val in (None, "", 0, 0.0):
        return "N/A"
    return f"₹{float(val):,.2f}"


def format_number(val, suffix="", decimals=2):
    if val in (None, ""):
        return "N/A"
    return f"{float(val):,.{decimals}f}{suffix}"


def format_crores(val):
    if val in (None, ""):
        return "N/A"
    return f"₹{float(val):,.2f} Cr"


def format_growth(pass_flag, yoy_pct):
    if pass_flag is True:
        status = "Pass (3Y Growing)"
    elif pass_flag is False:
        status = "Fail (Not 3Y Growing)"
    else:
        status = "Data Unavailable"
    if yoy_pct is not None:
        return f"{status} | Latest YoY: {yoy_pct:+.2f}%"
    return status


def style_signal_cell(val):
    tone = signal_tone(val)
    if tone == "bull":
        return "color: #22C55E; font-weight: 700;"
    if tone == "bear":
        return "color: #EF4444; font-weight: 700;"
    if tone == "neutral":
        return "color: #F59E0B; font-weight: 600;"
    return "color: #94A3B8;"


def build_price_chart(chart_df, symbol):
    """Create a clean dark-theme Plotly chart for daily Close, 50-DMA, and 200-DMA."""
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=chart_df.index,
            y=chart_df["close"],
            mode="lines",
            name="Close Price",
            line=dict(color="#38BDF8", width=2),
        )
    )
    fig.add_trace(
        go.Scatter(
            x=chart_df.index,
            y=chart_df["MA50"],
            mode="lines",
            name="50-Day MA",
            line=dict(color="#22C55E", width=1.6, dash="dot"),
        )
    )
    fig.add_trace(
        go.Scatter(
            x=chart_df.index,
            y=chart_df["MA200"],
            mode="lines",
            name="200-Day MA",
            line=dict(color="#F59E0B", width=1.6, dash="dash"),
        )
    )
    fig.update_layout(
        title=f"{symbol} — Daily Close vs 50-DMA & 200-DMA (Recent 180 Sessions)",
        paper_bgcolor="#111827",
        plot_bgcolor="#0B1120",
        font=dict(color="#E2E8F0"),
        height=380,
        margin=dict(l=20, r=20, t=45, b=20),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        xaxis=dict(gridcolor="#1E293B", title="Date"),
        yaxis=dict(gridcolor="#1E293B", title="Price (₹)"),
    )
    return fig


def build_research_summary(symbol, tech_data, tech_err, fund_data, fund_err):
    """Compose a plain-English, non-advisory research summary combining both modules."""
    parts = []

    if tech_data:
        daily_sig = tech_data["Daily"]
        weekly_sig = tech_data["Weekly"]
        monthly_sig = tech_data["Monthly"]
        ltp = tech_data["Last Trade Price"]
        ma50 = tech_data["50 Day Moving Avg"]
        ma200 = tech_data["200 Day Moving Avg"]
        n_trend = tech_data["N-Pattern Trend"]
        gfs = tech_data["GFS Setup"] or "No active GFS setup"
        mtf2 = tech_data["MTF2.0 Setup"] or "No active MTF 2.0 setup"

        ma_pos = (
            "above both its 50-day and 200-day moving averages"
            if ltp > ma50 and ltp > ma200
            else "below both its 50-day and 200-day moving averages"
            if ltp < ma50 and ltp < ma200
            else "between its 50-day and 200-day moving averages"
        )
        parts.append(
            f"<strong>Technical Overview:</strong> {symbol} last traded at <strong>{format_price(ltp)}</strong>, "
            f"sitting {ma_pos}. The Daily signal is <strong>{daily_sig}</strong> "
            f"(Weekly: <strong>{weekly_sig}</strong>, Monthly: <strong>{monthly_sig}</strong>), "
            f"with a Daily RSI of <strong>{format_number(tech_data['Daily RSI'])}</strong> and "
            f"ADX of <strong>{format_number(tech_data['ADX (14d)'])}</strong>. "
            f"The N-Pattern trend is <strong>{n_trend}</strong>; GFS status: <strong>{gfs}</strong>; "
            f"MTF 2.0 status: <strong>{mtf2}</strong>."
        )
    elif tech_err:
        parts.append(
            f"<strong>Technical Overview:</strong> Technical analysis could not be completed ({tech_err})."
        )

    if fund_data:
        rating = fund_data["Fundamental_Rating"]
        score = fund_data["Score"]
        score_pct = fund_data["Score_%"]
        mcap = format_crores(fund_data["Market_Cap_Cr"])
        pe = format_number(fund_data["Stock_PE"])
        sec_pe = format_number(fund_data["Sector_PE"])
        de = format_number(fund_data["Debt_to_Equity"])
        parts.append(
            f"<strong>Fundamental Overview:</strong> {symbol} achieved a <strong>{rating}</strong> fundamental rating "
            f"with a scorecard of <strong>{score} ({score_pct}%)</strong>. "
            f"Market capitalisation is <strong>{mcap}</strong>, Stock P/E is <strong>{pe}</strong> "
            f"(Sector Median P/E: <strong>{sec_pe}</strong>), and Debt-to-Equity stands at <strong>{de}</strong>."
        )
    elif fund_err:
        parts.append(
            f"<strong>Fundamental Overview:</strong> Fundamental analysis could not be completed ({fund_err})."
        )

    parts.append(
        "<span class='text-muted'>Note: This summary reflects your existing technical and fundamental calculation rules "
        "for personal research only and does not constitute automated trading advice or order execution.</span>"
    )
    return "<br><br>".join(parts)


# -------------------------------------------------
# 4. SIDEBAR NAVIGATION & DATA SOURCE STATUS
# -------------------------------------------------
if "symbol_input" not in st.session_state:
    st.session_state["symbol_input"] = "RELIANCE"
if "analysis_result" not in st.session_state:
    st.session_state["analysis_result"] = None

with st.sidebar:
    st.markdown("## Navigation")
    st.caption("My Stock Research Dashboard (v1.0)")

    st.markdown("### Quick Sample Stocks")
    st.caption("Click any NSE symbol to populate the search box:")
    btn_cols = st.columns(2)
    for idx, sym in enumerate(EXAMPLE_SYMBOLS):
        if btn_cols[idx % 2].button(sym, use_container_width=True, key=f"quick_{sym}"):
            st.session_state["symbol_input"] = sym

    st.markdown("### Data Source Status")
    if st.button("Check Flattrade Connection", use_container_width=True):
        ok, msg = check_flattrade_status()
        st.session_state["flattrade_status"] = (ok, msg)

    if "flattrade_status" not in st.session_state:
        ok, msg = check_flattrade_status()
        st.session_state["flattrade_status"] = (ok, msg)

    ft_ok, ft_msg = st.session_state["flattrade_status"]
    if ft_ok:
        st.markdown(f'<span class="badge badge-bull">Flattrade: Connected</span>', unsafe_allow_html=True)
    else:
        st.markdown(f'<span class="badge badge-bear">Flattrade: Attention Needed</span>', unsafe_allow_html=True)
        st.caption(ft_msg)

    st.markdown('<span class="badge badge-muted">Fundamentals: Screener.in (On-Demand)</span>', unsafe_allow_html=True)
    st.caption("Credentials are read locally from config.ini and flattrade_session_token.txt and are never displayed.")


# -------------------------------------------------
# 5. MAIN PAGE HEADER & SEARCH FORM
# -------------------------------------------------
st.title("My Stock Research Dashboard")
st.caption("Indian Stock Market Technical & Fundamental Research (NSE)")

status_col1, status_col2 = st.columns([2, 1])
with status_col1:
    ft_badge = (
        '<span class="badge badge-bull">Flattrade API: Active</span>'
        if ft_ok
        else '<span class="badge badge-bear">Flattrade API: Not Connected</span>'
    )
    st.markdown(
        f"Data Sources: {ft_badge} &nbsp; "
        f'<span class="badge badge-muted">Screener.in: Ready</span>',
        unsafe_allow_html=True,
    )
with status_col2:
    last_ts = (
        st.session_state["analysis_result"]["timestamp"]
        if st.session_state["analysis_result"]
        else "Not run yet"
    )
    st.markdown(
        f"<div style='text-align:right; color:#94A3B8; font-size:0.9rem;'>"
        f"Analysis Timestamp: <strong style='color:#F8FAFC;'>{last_ts}</strong></div>",
        unsafe_allow_html=True,
    )

with st.form("stock_search_form", clear_on_submit=False):
    input_col, btn_col = st.columns([4, 1])
    with input_col:
        entered_symbol = st.text_input(
            "Enter NSE Stock Symbol",
            value=st.session_state["symbol_input"],
            placeholder="e.g., RELIANCE, TCS, INFY, HDFCBANK, ICICIBANK, SBIN",
        )
    with btn_col:
        st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
        submitted = st.form_submit_button("Analyse Stock", type="primary", use_container_width=True)


# -------------------------------------------------
# 6. EXECUTE ANALYSIS ON BUTTON CLICK
# -------------------------------------------------
if submitted:
    clean_symbol = entered_symbol.strip().upper()
    st.session_state["symbol_input"] = clean_symbol

    if not clean_symbol or " " in clean_symbol:
        st.error("Please enter a valid single NSE stock symbol (for example: RELIANCE, TCS, INFY).")
    else:
        tech_data, tech_err = None, None
        fund_data, fund_err = None, None
        analysis_ts = datetime.now().strftime("%d %b %Y, %I:%M:%S %p")

        with st.spinner(f"Running technical and fundamental analysis for {clean_symbol}..."):
            # 1. Technical Analysis (Flattrade)
            try:
                equity_map = get_cached_nse_equity_map()
                tech_data = run_technical_analysis(clean_symbol, equity_map=equity_map)
                st.session_state["flattrade_status"] = (True, "Connected (Flattrade Session Active)")
            except TechnicalAnalysisError as exc:
                tech_err = str(exc)
            except Exception as exc:
                tech_err = f"Unexpected technical analysis error: {exc}"

            # 2. Fundamental Analysis (Screener.in)
            try:
                fund_data = analyze_stock(clean_symbol)
            except FundamentalAnalysisError as exc:
                fund_err = str(exc)
            except Exception as exc:
                fund_err = f"Unexpected fundamental analysis error: {exc}"

        st.session_state["analysis_result"] = {
            "symbol": clean_symbol,
            "timestamp": analysis_ts,
            "tech_data": tech_data,
            "tech_err": tech_err,
            "fund_data": fund_data,
            "fund_err": fund_err,
        }


# -------------------------------------------------
# 7. RESULTS DISPLAY
# -------------------------------------------------
res = st.session_state.get("analysis_result")

if res is None:
    st.info("Enter an NSE stock symbol above (for example, **RELIANCE**) and click **Analyse Stock** to begin.")
else:
    symbol = res["symbol"]
    analysis_ts = res["timestamp"]
    tech_data = res["tech_data"]
    tech_err = res["tech_err"]
    fund_data = res["fund_data"]
    fund_err = res["fund_err"]

    # Top Summary Strip
    company_sub = fund_data["Company_Name"] if fund_data and fund_data.get("Company_Name") else "NSE Equity"
    tech_signal_label = tech_data["Daily"] if tech_data else "Unavailable"
    fund_rating_label = fund_data["Fundamental_Rating"] if fund_data else "Unavailable"

    top1, top2, top3, top4 = st.columns(4)
    with top1:
        render_kpi_card("Stock Symbol", symbol, company_sub)
    with top2:
        render_kpi_card("Analysis Date & Time", analysis_ts, "Local system time")
    with top3:
        render_kpi_card(
            "Technical Signal (Daily)",
            tech_signal_label,
            f"LTP: {format_price(tech_data['Last Trade Price'])}" if tech_data else "Flattrade data unavailable",
            tone=signal_tone(tech_signal_label),
        )
    with top4:
        render_kpi_card(
            "Fundamental Rating",
            fund_rating_label,
            f"Score: {fund_data['Score']} ({fund_data['Score_%']}%)" if fund_data else "Screener data unavailable",
            tone=signal_tone(fund_rating_label),
        )

    tab_tech, tab_fund = st.tabs(["TAB 1: Technical Analysis", "TAB 2: Fundamental Analysis"])

    # -------------------------------------------------
    # TAB 1: TECHNICAL ANALYSIS
    # -------------------------------------------------
    with tab_tech:
        if tech_err:
            st.error(f"Technical Analysis Error: {tech_err}")
        elif tech_data:
            for warn in tech_data.get("Warnings", []):
                st.warning(warn)

            st.subheader("Multi-Timeframe Analysis")
            mtf_df = pd.DataFrame(
                [
                    {"Timeframe": "15 Minutes", "Signal": tech_data["15 Minutes"]},
                    {"Timeframe": "Hourly", "Signal": tech_data["Hourly"]},
                    {"Timeframe": "Daily", "Signal": tech_data["Daily"]},
                    {"Timeframe": "Weekly", "Signal": tech_data["Weekly"]},
                    {"Timeframe": "Monthly", "Signal": tech_data["Monthly"]},
                ]
            )
            st.dataframe(
                mtf_df.style.map(style_signal_cell, subset=["Signal"]),
                use_container_width=True,
                hide_index=True,
            )

            st.subheader("Core Price & Technical Indicators")
            c1, c2, c3, c4 = st.columns(4)
            with c1:
                render_kpi_card("Last Traded Price", format_price(tech_data["Last Trade Price"]))
            with c2:
                render_kpi_card(
                    "RSI (14d)",
                    format_number(tech_data["Daily RSI"]),
                    f"Weekly: {format_number(tech_data['Weekly RSI'])} | Monthly: {format_number(tech_data['Monthly RSI'])}",
                )
            with c3:
                render_kpi_card("ADX (14d)", format_number(tech_data["ADX (14d)"]), "Trend strength")
            with c4:
                render_kpi_card("ATR (14d)", format_number(tech_data["ATR (14d)"]), "Average true range")

            m1, m2 = st.columns(2)
            with m1:
                ma50_tone = "bull" if tech_data["Last Trade Price"] > tech_data["50 Day Moving Avg"] else "bear"
                render_kpi_card(
                    "50-Day Moving Average",
                    format_price(tech_data["50 Day Moving Avg"]),
                    "Price above 50-DMA" if ma50_tone == "bull" else "Price below 50-DMA",
                    tone=ma50_tone,
                )
            with m2:
                ma200_tone = "bull" if tech_data["Last Trade Price"] > tech_data["200 Day Moving Avg"] else "bear"
                render_kpi_card(
                    "200-Day Moving Average",
                    format_price(tech_data["200 Day Moving Avg"]),
                    "Price above 200-DMA" if ma200_tone == "bull" else "Price below 200-DMA",
                    tone=ma200_tone,
                )

            st.subheader("Swing Trading Setups (N-Pattern, GFS & MTF 2.0)")
            setup_col1, setup_col2 = st.columns(2)

            with setup_col1:
                n_gfs_df = pd.DataFrame(
                    [
                        {"Metric": "N-Pattern Trend", "Value": tech_data["N-Pattern Trend"] or "NEUTRAL"},
                        {"Metric": "N-Pattern Fresh Buy", "Value": tech_data["N-Pattern Fresh Buy"] or "No"},
                        {"Metric": "N-Pattern Buy Point", "Value": format_price(tech_data["N-Pattern Buy Point"])},
                        {"Metric": "N-Pattern Stop Loss", "Value": format_price(tech_data["N-Pattern Stop Loss"])},
                        {"Metric": "GFS Setup", "Value": tech_data["GFS Setup"] or "No Active Setup"},
                    ]
                )
                st.dataframe(
                    n_gfs_df.style.map(style_signal_cell, subset=["Value"]),
                    use_container_width=True,
                    hide_index=True,
                )

            with setup_col2:
                rr_val = tech_data["MTF2.0 R:R (T1)"]
                rr_str = f"1 : {rr_val}" if rr_val not in ("", None) else "N/A"
                mtf2_df = pd.DataFrame(
                    [
                        {"Metric": "MTF 2.0 Setup", "Value": tech_data["MTF2.0 Setup"] or "No Active Setup"},
                        {"Metric": "MTF 2.0 Status", "Value": tech_data["MTF2.0 Status"] or "N/A"},
                        {"Metric": "MTF 2.0 Entry", "Value": format_price(tech_data["MTF2.0 Entry (1H)"])},
                        {"Metric": "MTF 2.0 Stop Loss", "Value": format_price(tech_data["MTF2.0 SL"])},
                        {"Metric": "MTF 2.0 Target 1", "Value": format_price(tech_data["MTF2.0 T1 (Wk)"])},
                        {"Metric": "MTF 2.0 Target 2", "Value": format_price(tech_data["MTF2.0 T2 (161%)"])},
                        {"Metric": "Risk-Reward Ratio", "Value": rr_str},
                    ]
                )
                st.dataframe(
                    mtf2_df.style.map(style_signal_cell, subset=["Value"]),
                    use_container_width=True,
                    hide_index=True,
                )

            chart_df = tech_data.get("Chart_DF")
            if chart_df is not None and not chart_df.empty:
                st.plotly_chart(build_price_chart(chart_df, symbol), use_container_width=True)

    # -------------------------------------------------
    # TAB 2: FUNDAMENTAL ANALYSIS
    # -------------------------------------------------
    with tab_fund:
        if fund_err:
            st.error(f"Fundamental Analysis Error: {fund_err}")
        elif fund_data:
            for warn in fund_data.get("Warnings", []):
                st.warning(warn)

            f1, f2, f3, f4 = st.columns(4)
            with f1:
                render_kpi_card(
                    "Fundamental Rating",
                    fund_data["Fundamental_Rating"],
                    "Strong (>=75%) | Medium (>=50%) | Low (<50%)",
                    tone=signal_tone(fund_data["Fundamental_Rating"]),
                )
            with f2:
                render_kpi_card(
                    "Fundamental Score",
                    f"{fund_data['Score']} ({fund_data['Score_%']}%)",
                    "Passed / Evaluated Checks",
                    tone=signal_tone(fund_data["Fundamental_Rating"]),
                )
            with f3:
                render_kpi_card("Market Capitalisation", format_crores(fund_data["Market_Cap_Cr"]))
            with f4:
                render_kpi_card("Stock P/E", format_number(fund_data["Stock_PE"]))

            st.subheader("Key Fundamental Metrics")
            metrics_df = pd.DataFrame(
                [
                    {"Metric": "Market Capitalisation", "Value": format_crores(fund_data["Market_Cap_Cr"])},
                    {"Metric": "Stock P/E", "Value": format_number(fund_data["Stock_PE"])},
                    {"Metric": "Historical Median P/E (5Y)", "Value": format_number(fund_data["Hist_Median_PE"])},
                    {"Metric": "Sector Median P/E", "Value": format_number(fund_data["Sector_PE"])},
                    {"Metric": "Debt-to-Equity", "Value": format_number(fund_data["Debt_to_Equity"])},
                    {"Metric": "Liabilities-to-Assets", "Value": format_number(fund_data["Liab_to_Assets"])},
                    {
                        "Metric": "Revenue Growth",
                        "Value": format_growth(fund_data["Pass_Rev_Growth"], fund_data["Revenue_YoY_%"]),
                    },
                    {
                        "Metric": "EBITDA Growth",
                        "Value": format_growth(fund_data["Pass_EBITDA_Growth"], fund_data["EBITDA_YoY_%"]),
                    },
                    {
                        "Metric": "Profit Growth",
                        "Value": format_growth(fund_data["Pass_NetProfit_Growth"], fund_data["Profit_YoY_%"]),
                    },
                    {
                        "Metric": "Operating Cash Flow",
                        "Value": f"{format_crores(fund_data['OCF_Latest_Cr'])} "
                        f"({'Pass' if fund_data['Pass_OCF_Positive_Growing'] else 'Fail'})",
                    },
                    {"Metric": "Promoter Shareholding", "Value": format_number(fund_data["Promoter_Latest_%"], "%")},
                    {"Metric": "FII Shareholding", "Value": format_number(fund_data["FII_Latest_%"], "%")},
                    {"Metric": "DII Shareholding", "Value": format_number(fund_data["DII_Latest_%"], "%")},
                    {"Metric": "Fundamental Score", "Value": f"{fund_data['Score']} ({fund_data['Score_%']}%)"},
                    {"Metric": "Fundamental Rating", "Value": fund_data["Fundamental_Rating"]},
                ]
            )
            st.dataframe(metrics_df, use_container_width=True, hide_index=True)

            st.subheader("Fundamental Scorecard (Pass / Fail)")
            scorecard_df = pd.DataFrame(fund_data["Scorecard"])
            st.dataframe(
                scorecard_df.style.map(style_signal_cell, subset=["Status"]),
                use_container_width=True,
                hide_index=True,
            )

            if fund_data.get("Source_URL"):
                st.caption(f"Fundamental data source: {fund_data['Source_URL']}")

    # -------------------------------------------------
    # OVERALL RESEARCH SUMMARY
    # -------------------------------------------------
    st.subheader("Overall Research Summary")
    summary_html = build_research_summary(symbol, tech_data, tech_err, fund_data, fund_err)
    st.markdown(f'<div class="summary-box">{summary_html}</div>', unsafe_allow_html=True)
