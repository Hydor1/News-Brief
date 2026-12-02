"""Collect today's news and market numbers from free public sources.

No AI and no paid service here. Everything comes from:
  - RSS headline feeds (CNBC, MarketWatch, WSJ, FT, Bloomberg, Nikkei Asia,
    CoinDesk, TechCrunch, SpaceNews and others), listed in config.json
  - Google News searches limited to Reuters and AP, which have no RSS feeds
  - Yahoo Finance headlines for each watchlist stock (this includes company
    press releases from Business Wire, GlobeNewswire and PR Newswire)
  - SEC EDGAR 8-K filings for watchlist companies (only if SEC_CONTACT_EMAIL is set)
  - Yahoo Finance prices for the market numbers and the movers chart

Every source is optional. If one fails, it is skipped and named in the log.
"""

import datetime as dt
import email.utils
import html
import json
import os
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
UTC = dt.timezone.utc

# Watchlist names that need a different symbol on Yahoo Finance.
YAHOO_SYMBOL = {"BTCUSD": "BTC-USD", "ETHUSD": "ETH-USD"}
NOT_A_COMPANY = {"BTCUSD", "ETHUSD"}


def _get(url, timeout=20, ua=UA):
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _text(el):
    return (el.text or "").strip() if el is not None else ""


def _child(item, name):
    for c in item:
        if c.tag.split("}")[-1] == name:
            return c
    return None


def _date(s):
    if not s:
        return None
    try:
        d = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError):
        try:
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _clean(s, n=220):
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:n] + ("…" if len(s) > n else "")


def parse_feed(raw):
    """Read RSS 2.0 or Atom into a list of {title, link, published, summary, outlet}."""
    root = ET.fromstring(raw)
    items = [e for e in root.iter() if e.tag.split("}")[-1] in ("item", "entry")]
    out = []
    for it in items:
        title = _clean(_text(_child(it, "title")), 300)
        link_el = _child(it, "link")
        link = _text(link_el) or (link_el.get("href", "") if link_el is not None else "")
        pub = _date(_text(_child(it, "pubDate")) or _text(_child(it, "published")) or _text(_child(it, "updated")))
        summary = _clean(_text(_child(it, "description")) or _text(_child(it, "summary")))
        outlet = _text(_child(it, "source"))
        if title and link.startswith("http"):
            out.append({"title": title, "link": link, "published": pub, "summary": summary, "outlet": outlet})
    return out


def _feed_job(feed, since, per_feed):
    name, url = feed["name"], feed["url"]
    items = parse_feed(_get(url))
    out = []
    for x in items:
        if x["published"] and x["published"] < since:
            continue
        outlet = name
        if feed.get("google_news"):
            # Google News titles end with " - Reuters"; keep the real outlet name.
            outlet = x["outlet"] or name
            x["title"] = re.sub(r"\s+-\s+[^-]{2,40}$", "", x["title"])
            x["summary"] = ""
        out.append({**x, "source": outlet, "topic": feed.get("sector", "")})
        if len(out) >= per_feed:
            break
    return out


def _ticker_job(ticker, since):
    sym = YAHOO_SYMBOL.get(ticker, ticker)
    url = "https://feeds.finance.yahoo.com/rss/2.0/headline?" + urllib.parse.urlencode({"s": sym, "region": "US", "lang": "en-US"})
    out = []
    for x in parse_feed(_get(url)):
        if x["published"] and x["published"] < since:
            continue
        out.append({**x, "source": "Yahoo Finance", "topic": "watchlist", "ticker": ticker})
        if len(out) >= 5:
            break
    return out


def _sec_job(ticker, since, contact):
    url = "https://www.sec.gov/cgi-bin/browse-edgar?" + urllib.parse.urlencode(
        {"action": "getcompany", "CIK": ticker, "type": "8-K", "count": "5", "output": "atom"})
    out = []
    for x in parse_feed(_get(url, ua=f"NewsBriefApp/1.0 {contact}")):
        if x["published"] and x["published"] < since:
            continue
        out.append({**x, "title": f"{ticker} SEC filing: {x['title']}", "source": "SEC EDGAR",
                    "topic": "filing", "ticker": ticker})
    return out


def collect_news(cfg, now_utc, hours_back=30, log=print):
    since = now_utc - dt.timedelta(hours=hours_back)
    since_tickers = now_utc - dt.timedelta(hours=48)
    per_feed = cfg.get("max_items_per_feed", 20)
    on = {x["key"] for x in cfg.get("sectors", []) if x.get("on", True)}
    feeds = [f for f in cfg.get("feeds", []) if f.get("on", True) and (not on or f.get("sector", "markets") in on)]
    wl = cfg["watchlist"]
    contact = (os.environ.get("SEC_CONTACT_EMAIL") or "").strip()

    jobs = {}
    with ThreadPoolExecutor(max_workers=12) as ex:
        for f in feeds:
            jobs[ex.submit(_feed_job, f, since, per_feed)] = f["name"]
        for t in wl:
            jobs[ex.submit(_ticker_job, t, since_tickers)] = f"Yahoo Finance {t}"
        if contact:
            for t in wl:
                if t not in NOT_A_COMPANY:
                    jobs[ex.submit(_sec_job, t, since_tickers, contact)] = f"SEC {t}"
        results, ok, failed = [], [], []
        for fut, name in jobs.items():
            try:
                got = fut.result()
                results.extend(got)
                ok.append(f"{name} ({len(got)})")
            except Exception as e:
                failed.append(f"{name}: {type(e).__name__} {str(e)[:80]}")

    log(f"Sources read: {len(ok)} worked, {len(failed)} failed.")
    for f in failed:
        log(f"  could not read {f}")

    # Remove duplicates (same story from several feeds), newest first.
    seen, items = set(), []
    for x in sorted(results, key=lambda x: x["published"] or now_utc, reverse=True):
        key = re.sub(r"[^a-z0-9]", "", x["title"].lower())[:70]
        if key in seen or x["link"] in seen:
            continue
        seen.update([key, x["link"]])
        items.append(x)

    # Keep the list small enough for a free AI tier. Watchlist and filings first, then the rest.
    cap = cfg.get("max_items_for_ai", 160)
    wl_re = re.compile(r"\b(" + "|".join(re.escape(t) for t in wl) + r")\b")

    def priority(x):
        p = 0 if x.get("ticker") or wl_re.search(x["title"]) else 1
        return (p, -(x["published"] or now_utc).timestamp())

    items = sorted(items, key=priority)[:cap]
    items.sort(key=lambda x: x["published"] or now_utc, reverse=True)
    for i, x in enumerate(items, 1):
        x["id"] = f"n{i}"
    return items, {"worked": ok, "failed": failed}


# ------------------------------------------------------------ market numbers
def _quote(sym):
    q = urllib.parse.quote(sym)
    last_err = None
    for host in ("query1", "query2"):
        try:
            raw = _get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{q}?range=5d&interval=1d", timeout=15)
            meta = json.loads(raw)["chart"]["result"][0]["meta"]
            price = meta.get("regularMarketPrice")
            prev = meta.get("chartPreviousClose") or meta.get("previousClose")
            closes = json.loads(raw)["chart"]["result"][0].get("indicators", {}).get("quote", [{}])[0].get("close") or []
            closes = [c for c in closes if c is not None]
            # With range=5d, chartPreviousClose is 5 days back; use the last full close instead.
            if len(closes) >= 2:
                prev = closes[-2]
            if price is None or not prev:
                raise ValueError("no price")
            return {"price": float(price), "prev": float(prev), "pct": (float(price) - float(prev)) / float(prev) * 100}
        except Exception as e:
            last_err = e
    raise last_err


def collect_market(cfg, log=print):
    extra = {"^IXIC": "Nasdaq", "^GSPC": "S&P 500", "SMH": "SMH", "QQQ": "QQQ", "^TNX": "US10Y", "GC=F": "Gold"}
    syms = {YAHOO_SYMBOL.get(t, t): t for t in cfg["watchlist"]}
    for s in cfg.get("market_movers_extra", []):
        syms.setdefault(s, s)
    for s, n in extra.items():
        syms.setdefault(s, n)
    data, failed = {}, []
    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = {ex.submit(_quote, s): (s, name) for s, name in syms.items()}
        for fut, (s, name) in futs.items():
            try:
                data[name] = fut.result()
            except Exception:
                failed.append(name)
    log(f"Prices: {len(data)} found, {len(failed)} missing{(' (' + ', '.join(failed) + ')') if failed else ''}.")
    return data


def _signed(p):
    return f"{'+' if p > 0 else '−' if p < 0 else ''}{abs(p):.1f}%"


def build_figures(m):
    """The four key numbers, built from prices so the AI can't get them wrong."""
    figs = []

    def add(key, label, value, note, positive):
        figs.append({"label": label, "value": value, "note": note, "positive": positive})

    if "Nasdaq" in m:
        sp = m.get("S&P 500")
        note = f"S&P 500 {_signed(sp['pct'])}" if sp else ""
        add("nq", {"en": "Nasdaq Composite", "ar": "ناسداك المركب"}, _signed(m["Nasdaq"]["pct"]),
            {"en": note, "ar": note.replace("S&P 500", "إس آند بي 500")}, m["Nasdaq"]["pct"] > 0)
    if "SMH" in m:
        q = m.get("QQQ")
        note = f"QQQ {_signed(q['pct'])}" if q else ""
        add("smh", {"en": "Chip ETF (SMH)", "ar": "صندوق الرقائق SMH"}, _signed(m["SMH"]["pct"]),
            {"en": note, "ar": note}, m["SMH"]["pct"] > 0)
    btc = m.get("BTCUSD")
    if btc:
        add("btc", {"en": "Bitcoin", "ar": "بيتكوين"}, f"${btc['price']:,.0f}",
            {"en": f"{_signed(btc['pct'])} in 24h", "ar": f"{_signed(btc['pct'])} خلال 24 ساعة"}, False)
    y = m.get("US10Y")
    if y:
        add("y10", {"en": "US 10-year yield", "ar": "عائد السندات الأمريكية 10 سنوات"}, f"{y['price']:.2f}%",
            {"en": f"from {y['prev']:.2f}% last close", "ar": f"من {y['prev']:.2f}% عند آخر إغلاق"}, False)
    if len(figs) < 4 and "Gold" in m:
        g = m["Gold"]
        add("gold", {"en": "Gold", "ar": "الذهب"}, f"${g['price']:,.0f}",
            {"en": _signed(g["pct"]), "ar": _signed(g["pct"])}, False)
    return figs[:4]


def build_movers(m, watchlist, n=10):
    names = set(watchlist)
    rows = [(k, v["pct"]) for k, v in m.items() if k in names]
    rows = sorted(rows, key=lambda r: -abs(r[1]))[:n]
    return [{"ticker": k, "pct": round(p, 1)} for k, p in sorted(rows, key=lambda r: -r[1])]


def market_table(m):
    """Short text table of prices for the AI to read."""
    lines = [f"{k}: {v['price']:,.2f} ({_signed(v['pct'])} vs previous close)" for k, v in sorted(m.items())]
    return "\n".join(lines) or "(no prices available this run)"
