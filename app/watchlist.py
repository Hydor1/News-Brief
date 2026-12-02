"""Get the watchlist from wherever you keep it.

Checked in this order at the start of every run:
  1. TradingView: a shared watchlist link typed on the Settings page
     ("watchlist_source_url").
     Change the list in TradingView and the next run picks it up.
  2. The stocks typed on the Settings page ("watchlist").
  3. Yahoo Finance: a CSV file you exported from Yahoo, saved in the
     repository as watchlist.csv. Upload a fresh export to change it.
  (Older setups: the GitHub variable WATCHLIST_URL is used when the
  settings have neither a link nor typed stocks.)

If the link or file can't be read, the app uses the last list that worked
(saved in site/watchlist.json), then the typed stocks. A broken link never
leaves the page empty.
"""

import csv
import io
import json
import os
import re
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
LAST_GOOD = os.path.join(ROOT, "site", "watchlist.json")

# TradingView symbols look like "NASDAQ:TSLA" or "BITSTAMP:BTCUSD".
# Section headers inside a list look like "###Tech" and are skipped.
_TV_PAIR = r'"([A-Z0-9_]{2,20}):([A-Z0-9][A-Z0-9._!\-]{0,19})"'


def _clean(sym: str) -> str:
    s = sym.strip().upper()
    if ":" in s:
        s = s.split(":", 1)[1]
    # Yahoo writes crypto as BTC-USD; the brief uses BTCUSD.
    if re.fullmatch(r"[A-Z]{2,6}-USD", s):
        s = s.replace("-", "")
    return s


def _dedupe(items):
    out = []
    for x in items:
        if x and x not in out:
            out.append(x)
    return out


def parse_tradingview(html: str):
    # Prefer an explicit "symbols": [...] array in the page data.
    for m in re.finditer(r'"symbols"\s*:\s*\[(.*?)\]', html, re.S):
        found = [f"{a}:{b}" for a, b in re.findall(_TV_PAIR, m.group(1))]
        if found:
            return _dedupe(_clean(x) for x in found)
    return []


def fetch_tradingview(url: str):
    if not re.match(r"^https://([a-z]{2,3}\.)?tradingview\.com/", url or ""):
        raise ValueError("WATCHLIST_URL must be a tradingview.com link")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (news-brief)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        html = r.read().decode("utf-8", "replace")
    syms = parse_tradingview(html)
    if not syms:
        raise ValueError("no symbols found on the shared page (is sharing still turned on?)")
    return syms


def parse_yahoo_csv(text: str):
    rows = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    col = next((c for c in (rows.fieldnames or []) if c.strip().lower() == "symbol"), None)
    if not col:
        raise ValueError("watchlist.csv has no 'Symbol' column")
    return _dedupe(_clean(r[col]) for r in rows if (r.get(col) or "").strip())


def get_watchlist(cfg: dict):
    """Return (list_of_tickers, where_it_came_from)."""
    typed = list(cfg.get("watchlist") or [])
    url = (cfg.get("watchlist_source_url") or "").strip()
    if not url and not typed:
        url = (os.environ.get("WATCHLIST_URL") or "").strip()
    csv_path = os.path.join(ROOT, "watchlist.csv")
    try:
        if url:
            syms, src = fetch_tradingview(url), "TradingView"
        elif typed:
            return typed, "settings"
        elif os.path.exists(csv_path):
            with open(csv_path, encoding="utf-8") as f:
                syms, src = parse_yahoo_csv(f.read()), "Yahoo Finance export"
        else:
            return [], "settings"
        if len(syms) > 100:
            syms = syms[:100]
        os.makedirs(os.path.dirname(LAST_GOOD), exist_ok=True)
        with open(LAST_GOOD, "w", encoding="utf-8") as f:
            json.dump({"source": src, "watchlist": syms, "repo": os.environ.get("GITHUB_REPOSITORY", "")}, f, indent=1)
        print(f"Watchlist from {src}: {', '.join(syms)}")
        return syms, src
    except Exception as e:
        print(f"WARNING: could not read the watchlist source ({e}). Using the last good list.")
        try:
            with open(LAST_GOOD, encoding="utf-8") as f:
                saved = json.load(f)
            here = os.environ.get("GITHUB_REPOSITORY", "")
            if here and saved.get("repo") and saved["repo"] != here:
                raise ValueError("saved list belongs to another copy")
            return saved["watchlist"], saved["source"] + " (last good copy)"
        except Exception:
            return list(cfg.get("watchlist") or []), "settings"
