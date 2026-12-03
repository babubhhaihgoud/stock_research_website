# My Stock Research Dashboard

A clean, beginner-friendly Indian Stock Market Research Dashboard built with **Python** and **Streamlit**.
It reuses the exact technical analysis logic from your Flattrade scanner (`01_Investing_scanning_for_Swing_Trading_v2.py`) and the exact fundamental scorecard logic from your Screener script (`02_Sceener_for_Swing_Trading_Fundamentals.py`) without modifying your original files.

## Project Structure

```text
stock_research_website/
├── app.py
├── technical_analysis.py
├── fundamental_analysis.py
├── requirements.txt
├── config.ini
├── flattrade_session_token.txt
├── .gitignore
└── README.md
```

## Setup Instructions

1. **Extract or open the `stock_research_website` folder** in your terminal / PyCharm.
2. **Copy your existing Flattrade files** into `stock_research_website/`:
   - Replace `config.ini` with your working `config.ini` (containing `[Flattrade_APP_m]` with `user` and `pwd`).
   - Replace `flattrade_session_token.txt` with your active daily Flattrade session token.
3. **Install the required packages** (in the same Python environment where `NorenRestApiPy_Flattrade` is already installed):

   ```bash
   pip install -r requirements.txt
   ```

4. **Start the website**:

   ```bash
   streamlit run app.py
   ```

5. Your browser will open automatically (usually at `http://localhost:8501`). Enter `RELIANCE` (or click a sample stock in the sidebar) and click **Analyse Stock**.

## Notes

- Credentials are read locally from `config.ini` and `flattrade_session_token.txt` and are never displayed on the website.
- If Flattrade or Screener.in cannot be reached or returns incomplete data, the dashboard displays a clear error message instead of fabricated values.
- This dashboard is for personal stock research only and does not place orders or generate automated trading recommendations.
