"""
fundamental_analysis.py
=======================
Fundamental analysis module for "My Stock Research Dashboard".

Reuses the exact extraction, scorecard rules, and rating classification from:
    02_Sceener_for_Swing_Trading_Fundamentals.py

No scoring rules or thresholds have been modified. This module adds robust
error handling for network/HTTP failures, rate limits, and incomplete tables,
and never fabricates missing financial ratios.
"""

from io import StringIO

import pandas as pd
import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}


class FundamentalAnalysisError(Exception):
    """Custom exception for user-friendly fundamental data retrieval errors."""


def clean_num(val):
    """Convert Screener strings like '4,512.50' or '45.2%' into floats."""
    if pd.isna(val):
        return None
    s = str(val).replace(",", "").replace("%", "").replace("₹", "").replace("Cr.", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def fetch_screener_page(symbol):
    """
    Fetch consolidated page first; fall back to standalone if empty.
    Handles HTTP errors, rate limits (429), invalid symbols (404), and timeouts cleanly.
    """
    clean_symbol = str(symbol or "").strip().upper()
    if not clean_symbol or " " in clean_symbol:
        raise FundamentalAnalysisError(
            "Please enter a valid NSE stock symbol (for example: RELIANCE, TCS, INFY)."
        )

    session = requests.Session()
    session.headers.update(HEADERS)

    last_status = None
    for suffix in ["consolidated/", ""]:
        url = f"https://www.screener.in/company/{clean_symbol}/{suffix}"
        try:
            resp = session.get(url, timeout=15)
        except requests.exceptions.Timeout as exc:
            raise FundamentalAnalysisError(
                "Fundamental data source timed out while fetching company financials. Please try again shortly."
            ) from exc
        except requests.exceptions.RequestException as exc:
            raise FundamentalAnalysisError(
                f"Unable to reach fundamental data source (network error): {type(exc).__name__}"
            ) from exc

        last_status = resp.status_code

        if resp.status_code == 429:
            raise FundamentalAnalysisError(
                "Fundamental data source rate-limited the request (HTTP 429). "
                "Please wait a moment before analysing another stock."
            )
        if resp.status_code == 403:
            raise FundamentalAnalysisError(
                "Access to the fundamental data source was blocked (HTTP 403). "
                "Please try again later or verify network access."
            )
        if resp.status_code == 200:
            soup = BeautifulSoup(resp.text, "lxml")
            # Check if P&L table actually has data
            if soup.select("#profit-loss table tbody tr"):
                return session, soup, url

    if last_status == 404:
        raise FundamentalAnalysisError(
            f"Stock symbol '{clean_symbol}' was not found on Screener.in. "
            "Please verify the NSE symbol."
        )

    raise FundamentalAnalysisError(
        f"Could not retrieve valid financial tables for '{clean_symbol}' (HTTP {last_status})."
    )


def parse_section_table(soup, section_id):
    """Parse a Screener HTML section (#profit-loss, #balance-sheet, etc.) into a DataFrame."""
    table = soup.select_one(f"#{section_id} table")
    if not table:
        return pd.DataFrame()
    try:
        tables = pd.read_html(StringIO(str(table)))
        if not tables:
            return pd.DataFrame()
        df = tables[0]
    except Exception:
        return pd.DataFrame()

    df.rename(columns={df.columns[0]: "Metric"}, inplace=True)
    # Clean trailing '+' signs Screener adds to expandable rows
    df["Metric"] = df["Metric"].astype(str).str.replace(r"\s*\+$", "", regex=True).str.strip()
    df.set_index("Metric", inplace=True)
    return df


def get_row_values(df, row_keywords, last_n=4):
    """Find a row matching any keyword and return the last N numeric values (excluding TTM)."""
    if df.empty:
        return []
    cols = [c for c in df.columns if "TTM" not in str(c).upper()]
    for idx in df.index:
        if any(k.lower() in str(idx).lower() for k in row_keywords):
            vals = [clean_num(df.loc[idx, c]) for c in cols[-last_n:]]
            return [v for v in vals if v is not None]
    return []


def is_yoy_growing(values):
    """Return True if the last 3 years show consistent upward expansion."""
    if len(values) < 3:
        return False
    return values[-1] > values[-2] > values[-3]


def calc_latest_yoy_pct(values):
    """Compute latest year-over-year percentage change from extracted annual series for display."""
    if len(values) < 2 or values[-2] in (None, 0):
        return None
    return round(((values[-1] - values[-2]) / abs(values[-2])) * 100.0, 2)


def get_historical_and_sector_pe(session, soup):
    """Fetch 5-Year Median P/E from Screener chart API and Sector Median P/E from peers."""
    company_id_el = soup.select_one("[data-company-id]")
    warehouse_id_el = soup.select_one("[data-warehouse-id]")
    company_id = company_id_el.get("data-company-id") if company_id_el else None
    warehouse_id = warehouse_id_el.get("data-warehouse-id") if warehouse_id_el else None

    median_hist_pe = None
    sector_pe = None

    # 1. Historical Median P/E (5 Years)
    if company_id:
        try:
            chart_url = (
                f"https://www.screener.in/api/company/{company_id}/chart/"
                "?q=Price+to+Earning-Median+PE-EPS&days=1825"
            )
            r = session.get(chart_url, timeout=15)
            if r.status_code == 200:
                datasets = r.json().get("datasets", [])
                for ds in datasets:
                    if "Median PE" in ds.get("label", ""):
                        vals = ds.get("values", [])
                        if vals:
                            median_hist_pe = clean_num(vals[-1][1])
        except Exception:
            median_hist_pe = None

    # 2. Sector P/E (Median of peers)
    if warehouse_id:
        try:
            peers_url = f"https://www.screener.in/api/company/{warehouse_id}/peers/"
            r = session.get(peers_url, timeout=15)
            if r.status_code == 200:
                peer_tables = pd.read_html(StringIO(r.text))
                if peer_tables:
                    pdf = peer_tables[0]
                    pe_col = [c for c in pdf.columns if "P/E" in str(c)]
                    if pe_col:
                        # Last row in Screener's peer table is usually the Median
                        med_row = pdf[pdf.iloc[:, 1].astype(str).str.contains("Median", case=False, na=False)]
                        if not med_row.empty:
                            sector_pe = clean_num(med_row[pe_col[0]].values[0])
                        else:
                            pe_vals = pdf[pe_col[0]].apply(clean_num).dropna()
                            sector_pe = round(float(pe_vals.median()), 2) if not pe_vals.empty else None
        except Exception:
            sector_pe = None

    return median_hist_pe, sector_pe


def calculate_rating(result):
    """Score all Pass_* criteria and classify into Strong, Medium, or Low."""
    pass_keys = [k for k in result.keys() if k.startswith("Pass_")]
    valid_checks = [result[k] for k in pass_keys if result[k] is not None]

    total = len(valid_checks)
    passed = sum(1 for v in valid_checks if v is True)
    score_pct = round((passed / total) * 100, 1) if total > 0 else 0.0

    if score_pct >= 75.0:
        rating = "Strong"
    elif score_pct >= 50.0:
        rating = "Medium"
    else:
        rating = "Low"

    return f"{passed}/{total}", score_pct, rating


def build_scorecard_rows(result):
    """Build a clean Pass/Fail checklist table for display in Streamlit."""
    check_definitions = [
        ("Market Cap >= ₹4,000 Cr", "Pass_MCap_gt_4000", "Market_Cap_Cr", lambda v: f"₹{v:,.2f} Cr"),
        ("Debt-to-Equity < 1.0", "Pass_DE_lt_1", "Debt_to_Equity", lambda v: f"{v:.2f}"),
        ("Stock P/E < 60 & <= Sector P/E", "Pass_PE_Check", "Stock_PE", lambda v: f"{v:.2f}"),
        ("Revenue Growing (3Y YoY)", "Pass_Rev_Growth", "Revenue_YoY_%", lambda v: f"{v:+.2f}% YoY"),
        ("EBITDA Growing (3Y YoY)", "Pass_EBITDA_Growth", "EBITDA_YoY_%", lambda v: f"{v:+.2f}% YoY"),
        ("Profit Before Tax Growing (3Y YoY)", "Pass_PBT_Growth", "PBT_YoY_%", lambda v: f"{v:+.2f}% YoY"),
        ("Net Profit Growing (3Y YoY)", "Pass_NetProfit_Growth", "Profit_YoY_%", lambda v: f"{v:+.2f}% YoY"),
        ("Total Assets Growing (3Y YoY)", "Pass_Assets_Growth", "Total_Assets_Latest_Cr", lambda v: f"₹{v:,.2f} Cr"),
        ("Liabilities-to-Assets < 0.50", "Pass_Liab_lt_50pct", "Liab_to_Assets", lambda v: f"{v:.2f}"),
        ("Operating Cash Flow Positive & Growing", "Pass_OCF_Positive_Growing", "OCF_Latest_Cr", lambda v: f"₹{v:,.2f} Cr"),
        ("Reserves Growing (3Y YoY)", "Pass_Reserves_Growing", "Reserves_Latest_Cr", lambda v: f"₹{v:,.2f} Cr"),
        ("Promoter Holding Stable (4Q)", "Pass_Promoter_Stable", "Promoter_Latest_%", lambda v: f"{v:.2f}%"),
        ("FII Holding Rising (4Q)", "Pass_FII_Rising", "FII_Latest_%", lambda v: f"{v:.2f}%"),
        ("DII Holding Rising (4Q)", "Pass_DII_Rising", "DII_Latest_%", lambda v: f"{v:.2f}%"),
        ("Retail Holding Controlled (< +2% over 4Q)", "Pass_Retail_Controlled", "Public_Latest_%", lambda v: f"{v:.2f}%"),
    ]

    rows = []
    for label, pass_key, metric_key, formatter in check_definitions:
        raw_pass = result.get(pass_key)
        raw_val = result.get(metric_key)
        val_display = formatter(raw_val) if raw_val is not None else "N/A"
        if raw_pass is True:
            status = "Pass"
        elif raw_pass is False:
            status = "Fail"
        else:
            status = "Data Unavailable"
        rows.append({
            "Fundamental Check": label,
            "Observed Value": val_display,
            "Status": status,
        })
    return rows


def analyze_stock_from_soup(symbol, soup, url, hist_pe=None, sector_pe=None):
    """
    Core fundamental parsing and scoring logic from a BeautifulSoup document.
    Separated from HTTP calls so it can also be unit-tested cleanly.
    """
    company_name_el = soup.select_one("h1")
    company_name = company_name_el.get_text(strip=True) if company_name_el else symbol.upper()

    # --- 1. Top Ratios ---
    top_ratios = {}
    for li in soup.select("#top-ratios li"):
        name_el = li.select_one(".name")
        val_el = li.select_one(".number")
        if name_el and val_el:
            top_ratios[name_el.text.strip()] = clean_num(val_el.text.strip())

    mcap = top_ratios.get("Market Cap")
    stock_pe = top_ratios.get("Stock P/E")

    # --- 2. Financial & Balance Sheet Tables ---
    pl_df = parse_section_table(soup, "profit-loss")
    bs_df = parse_section_table(soup, "balance-sheet")
    cf_df = parse_section_table(soup, "cash-flow")
    sh_df = parse_section_table(soup, "shareholding")

    # Revenue, EBITDA (Operating Profit), PBT, Net Profit
    rev = get_row_values(pl_df, ["Sales", "Revenue"])
    ebitda = get_row_values(pl_df, ["Operating Profit", "Financing Profit"])
    pbt = get_row_values(pl_df, ["Profit before tax"])
    net_inc = get_row_values(pl_df, ["Net Profit"])

    # Balance Sheet: Equity, Reserves, Borrowings, Total Assets, Total Liabilities
    eq_cap = get_row_values(bs_df, ["Equity Capital"])
    reserves = get_row_values(bs_df, ["Reserves"])
    borrowings = get_row_values(bs_df, ["Borrowings"])
    other_liab = get_row_values(bs_df, ["Other Liabilities"])
    total_assets = get_row_values(bs_df, ["Total Assets"])

    # Debt-to-Equity = Borrowings / (Equity Capital + Reserves)
    debt_to_equity = None
    if eq_cap and reserves and borrowings:
        net_worth = eq_cap[-1] + reserves[-1]
        if net_worth > 0:
            debt_to_equity = round(borrowings[-1] / net_worth, 2)

    # Total External Liabilities = Borrowings + Other Liabilities
    liab_to_assets = None
    if borrowings and other_liab and total_assets and total_assets[-1] > 0:
        ext_liab = borrowings[-1] + other_liab[-1]
        liab_to_assets = round(ext_liab / total_assets[-1], 2)

    # Operating Cash Flow
    ocf = get_row_values(cf_df, ["Cash from Operating Activity"])

    # --- 3. Shareholding Pattern (Latest vs 3 Quarters Ago) ---
    promoters = get_row_values(sh_df, ["Promoters"], last_n=4)
    fiis = get_row_values(sh_df, ["FIIs"], last_n=4)
    diis = get_row_values(sh_df, ["DIIs"], last_n=4)
    public = get_row_values(sh_df, ["Public"], last_n=4)

    promoter_stable = (promoters[-1] >= promoters[0] - 0.5) if len(promoters) >= 2 else None
    fii_rising = (fiis[-1] > fiis[0]) if len(fiis) >= 2 else None
    dii_rising = (diis[-1] > diis[0]) if len(diis) >= 2 else None
    retail_not_spiking = ((public[-1] - public[0]) < 2.0) if len(public) >= 2 else None

    # --- Rule Evaluation Scorecard (Exact Existing Rules) ---
    result = {
        "Symbol": symbol.upper(),
        "Company_Name": company_name,
        "Market_Cap_Cr": mcap,
        "Pass_MCap_gt_4000": (mcap is not None and mcap >= 4000),
        "Debt_to_Equity": debt_to_equity,
        "Pass_DE_lt_1": (debt_to_equity is not None and debt_to_equity < 1.0),
        "Stock_PE": stock_pe,
        "Hist_Median_PE": hist_pe,
        "Sector_PE": sector_pe,
        "Pass_PE_Check": (
            stock_pe is not None
            and stock_pe < 60
            and (sector_pe is None or stock_pe <= sector_pe)
        ),
        "Revenue_Latest_Cr": rev[-1] if rev else None,
        "Revenue_YoY_%": calc_latest_yoy_pct(rev),
        "Pass_Rev_Growth": is_yoy_growing(rev),
        "EBITDA_Latest_Cr": ebitda[-1] if ebitda else None,
        "EBITDA_YoY_%": calc_latest_yoy_pct(ebitda),
        "Pass_EBITDA_Growth": is_yoy_growing(ebitda),
        "PBT_YoY_%": calc_latest_yoy_pct(pbt),
        "Pass_PBT_Growth": is_yoy_growing(pbt),
        "Profit_Latest_Cr": net_inc[-1] if net_inc else None,
        "Profit_YoY_%": calc_latest_yoy_pct(net_inc),
        "Pass_NetProfit_Growth": is_yoy_growing(net_inc),
        "Total_Assets_Latest_Cr": total_assets[-1] if total_assets else None,
        "Pass_Assets_Growth": is_yoy_growing(total_assets),
        "Liab_to_Assets": liab_to_assets,
        "Pass_Liab_lt_50pct": (liab_to_assets is not None and liab_to_assets < 0.50),
        "OCF_Latest_Cr": ocf[-1] if ocf else None,
        "OCF_YoY_%": calc_latest_yoy_pct(ocf),
        "Pass_OCF_Positive_Growing": (
            len(ocf) >= 2 and ocf[-1] > 0 and ocf[-1] > ocf[-2]
        ),
        "Reserves_Latest_Cr": reserves[-1] if reserves else None,
        "Pass_Reserves_Growing": is_yoy_growing(reserves),
        "Promoter_Latest_%": promoters[-1] if promoters else None,
        "Pass_Promoter_Stable": promoter_stable,
        "FII_Latest_%": fiis[-1] if fiis else None,
        "Pass_FII_Rising": fii_rising,
        "DII_Latest_%": diis[-1] if diis else None,
        "Pass_DII_Rising": dii_rising,
        "Public_Latest_%": public[-1] if public else None,
        "Pass_Retail_Controlled": retail_not_spiking,
        "Source_URL": url,
    }

    # --- Overall Fundamental Rating ---
    score_str, score_pct, rating = calculate_rating(result)
    result["Score"] = score_str
    result["Score_%"] = score_pct
    result["Fundamental_Rating"] = rating
    result["Scorecard"] = build_scorecard_rows(result)

    warnings = []
    if hist_pe is None:
        warnings.append("5-Year Historical Median P/E could not be retrieved from Screener chart data.")
    if sector_pe is None:
        warnings.append("Sector Median P/E could not be retrieved from Screener peer data.")
    if sh_df.empty:
        warnings.append("Shareholding pattern table was unavailable for this company.")
    result["Warnings"] = warnings

    return result


def analyze_stock(symbol):
    """End-to-end single-stock fundamental analysis using Screener.in."""
    session, soup, url = fetch_screener_page(symbol)
    hist_pe, sector_pe = get_historical_and_sector_pe(session, soup)
    return analyze_stock_from_soup(symbol, soup, url, hist_pe=hist_pe, sector_pe=sector_pe)
