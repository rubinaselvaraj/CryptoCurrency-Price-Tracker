#!/usr/bin/env python3

import argparse
import time
import re
import os
from datetime import datetime
import pandas as pd

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from webdriver_manager.chrome import ChromeDriverManager
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

# -------------------------
# Helper functions
# -------------------------
def setup_driver(headless: bool):
    opts = Options()
    if headless:
        opts.add_argument("--headless=new")
        opts.add_argument("--disable-gpu")
    # Common useful flags
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--window-size=1920,1080")
    # prevent detection sometimes
    opts.add_argument("--disable-blink-features=AutomationControlled")

    driver = webdriver.Chrome(service=Service(ChromeDriverManager().install()), options=opts)
    return driver

def wait_for_table(driver, timeout=15):
    """
    Wait until a table body with rows appears on the page. CoinMarketCap uses a table-like list.
    """
    try:
        # Wait for at least a single table row to appear under any table/tbody
        WebDriverWait(driver, timeout).until(
            EC.presence_of_element_located((By.XPATH, "//table//tbody/tr"))
        )
    except Exception:
        # fallback: sometimes CoinMarketCap uses div lists; wait for rows with 'tr' fallback
        pass

def parse_amount(amount_str: str):
    """ Convert amount strings like '$1,234.56' or '$1.23B' into string-normalized value.
        We return the raw string cleaned for CSV; numeric conversion left for user.
    """
    if amount_str is None:
        return ""
    return amount_str.replace(",", "").strip()

def extract_from_row(row):
    """
    Try to robustly extract coin info from a selenium row element.
    Returns dict with keys: name, symbol, price, change_24h, market_cap
    """
    try:
        tds = row.find_elements(By.TAG_NAME, "td")
        # Many site layouts: coin details often in td index 2 (0-based), price in another column.
        # We'll capture a textual snapshot of tds and attempt to parse consistently.
        td_texts = [td.text for td in tds if td.text.strip() != ""]
        joined = " || ".join(td_texts)

        # Basic heuristics using regex:
        # find all $ amounts (price, market cap, maybe volume)
        dollar_amounts = re.findall(r'\$\s?[\d,\.]+(?:[MBT]?)', joined)
        # find percent amounts like -2.34% or +12.3%
        percent = re.search(r'[+\-]?\d+(?:\.\d+)?\s?%', joined)
        change_24h = percent.group(0).strip() if percent else ""

        # Coin name & symbol: attempt to get from first td that contains letters (td_texts[0] or [1] or [2])
        coin_name = ""
        coin_symbol = ""
        # Try common positions for name:
        for candidate in td_texts[:4]:
            # candidate often like:
            # "Bitcoin BTC" or "Bitcoin\nBTC" or "Bitcoin\nBTC\n$xx..."
            if re.search(r'[A-Za-z]', candidate):
                # split by newline or spaces to separate symbol
                parts = candidate.splitlines()
                if len(parts) >= 2:
                    coin_name = parts[0].strip()
                    coin_symbol = parts[1].strip()
                    break
                else:
                    # try words - symbol usually 2-5 uppercase letters
                    words = candidate.split()
                    # if ends with uppercase symbol
                    if len(words) >= 2 and re.match(r'^[A-Z]{2,6}$', words[-1]):
                        coin_symbol = words[-1]
                        coin_name = " ".join(words[:-1])
                        break
                    else:
                        # fallback to first word as name
                        coin_name = candidate.strip()
                        coin_symbol = ""
                        # don't break yet; maybe a better candidate later
        # price: assume first dollar amount is price
        price = dollar_amounts[0] if dollar_amounts else ""
        market_cap = dollar_amounts[-1] if len(dollar_amounts) >= 2 else ""

        # Clean values
        price = parse_amount(price)
        market_cap = parse_amount(market_cap)

        return {
            "name": coin_name,
            "symbol": coin_symbol,
            "price": price,
            "change_24h": change_24h,
            "market_cap": market_cap
        }
    except Exception as e:
        return {"name": "", "symbol": "", "price": "", "change_24h": "", "market_cap": ""}

# -------------------------
# Main scraping flow
# -------------------------
def scrape_top_n(url="https://coinmarketcap.com/", top_n=10, headless=True, timeout=15):
    driver = setup_driver(headless=headless)
    try:
        driver.get(url)
        wait_for_table(driver, timeout=timeout)

        # Locate table rows; CoinMarketCap may render a table with tbody > tr for listings
        try:
            rows = driver.find_elements(By.XPATH, "//table//tbody/tr")
        except Exception:
            # fallback: find row-like elements
            rows = driver.find_elements(By.XPATH, "//div[contains(@class,'cmc-table-row') or contains(@class,'tableRow')]")

        results = []
        count = 0
        for row in rows:
            if count >= top_n:
                break
            info = extract_from_row(row)
            # If we failed to identify name, still try to read row.text first line as name
            if not info["name"]:
                txt = row.text.strip()
                info["name"] = txt.splitlines()[0] if txt else ""
            results.append(info)
            count += 1

        return results
    finally:
        driver.quit()

# -------------------------
# CSV writing
# -------------------------
def append_to_csv(records, csv_path="crypto_prices.csv"):
    """
    records: list of dicts with keys: name, symbol, price, change_24h, market_cap
    Appends timestamped rows to CSV (creates file with header if doesn't exist).
    """
    if not records:
        return

    now = datetime.utcnow().isoformat(sep=' ', timespec='seconds')  # UTC timestamp
    rows = []
    for r in records:
        rows.append({
            "timestamp_utc": now,
            "name": r.get("name",""),
            "symbol": r.get("symbol",""),
            "price": r.get("price",""),
            "change_24h": r.get("change_24h",""),
            "market_cap": r.get("market_cap","")
        })
    df = pd.DataFrame(rows)
    header = not os.path.exists(csv_path)
    df.to_csv(csv_path, mode='a', index=False, header=header)

# -------------------------
# CLI and usage
# -------------------------
def main():
    parser = argparse.ArgumentParser(description="Cryptocurrency Price Tracker - Scrapes top N from CoinMarketCap and saves to CSV.")
    parser.add_argument("--top", "-n", type=int, default=10, help="Top N coins to scrape (default 10).")
    parser.add_argument("--csv", "-o", type=str, default="crypto_prices.csv", help="CSV file to append results.")
    parser.add_argument("--headless", action="store_true", help="Run browser in headless mode.")
    parser.add_argument("--interval", type=int, default=0, help="If >0, repeat scraping every INTERVAL seconds (continuous logging).")
    parser.add_argument("--one-shot", action="store_true", help="Deprecated alias; same as running once.")
    parser.add_argument("--filter-price-above", type=float, default=None, help="Optional: output only coins with price above this value (float).")
    parser.add_argument("--top-gainers", action="store_true", help="Optional: show top gainers by 24h change from captured set.")
    args = parser.parse_args()

    def run_once():
        print(f"[{datetime.utcnow().isoformat(sep=' ', timespec='seconds')}] Starting scrape (top {args.top})...")
        try:
            recs = scrape_top_n(top_n=args.top, headless=args.headless)
            if not recs:
                print("No records scraped — site layout may have changed.")
                return
            # Optionally filter by price (note: price strings are like $1234.56 or 1,234 -> need numeric parse)
            def numeric_price(s):
                if not s:
                    return None
                m = re.search(r'([\d,]+(?:\.\d+)?)', s)
                if not m:
                    return None
                try:
                    return float(m.group(1).replace(",",""))
                except:
                    return None

            if args.filter_price_above is not None:
                recs = [r for r in recs if (numeric_price(r["price"]) or 0) > args.filter_price_above]

            # If user requested top gainers (sort by numeric percent)
            if args.top_gainers:
                def pct_value(s):
                    if not s:
                        return 0.0
                    m = re.search(r'([+\-]?\d+(?:\.\d+)?)', s)
                    if not m:
                        return 0.0
                    try:
                        return float(m.group(1))
                    except:
                        return 0.0
                recs = sorted(recs, key=lambda r: pct_value(r["change_24h"]), reverse=True)

            append_to_csv(recs, csv_path=args.csv)
            print(f"Appended {len(recs)} records to {args.csv}.")
            # Print a quick table to console
            df = pd.DataFrame(recs)
            print(df.to_string(index=False))
        except Exception as e:
            print("Error during scraping:", str(e))

    # run once or in interval loop
    run_once()
    if args.interval and args.interval > 0:
        print(f"Entering continuous mode: scraping every {args.interval} seconds. Press Ctrl+C to stop.")
        try:
            while True:
                time.sleep(args.interval)
                run_once()
        except KeyboardInterrupt:
            print("Stopped by user.")

if __name__ == "__main__":
    main()
