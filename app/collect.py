"""Collect today's news and market numbers from free public sources.

No AI and no paid service here. Everything comes from:
  - the news sources in your settings. Each can be an RSS feed or any normal
    website address: for a website, the app follows the feed link the site
    advertises, and if it has none, reads that site's headlines from Google News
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
import time
import urllib.parse
import urllib.error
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


_LINK_TAG = re.compile(r"<link\b[^>]*>", re.I)


def _discover_feed(page_url, raw):
    """Find the RSS/Atom link a normal web page advertises in its <head>."""
    text = raw[:400000].decode("utf-8", "replace")
    for tag in _LINK_TAG.findall(text):
        t = tag.lower()
        if "alternate" in t and ("rss+xml" in t or "atom+xml" in t):
            m = re.search(r"href\s*=\s*[\"']([^\"']+)", tag, re.I)
            if m:
                return urllib.parse.urljoin(page_url, html.unescape(m.group(1)))
    return None


def _google_site_url(page_url):
    host = (urllib.parse.urlparse(page_url).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if not host:
        raise ValueError("not a web address")
    return "https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": f"site:{host} when:1d", "hl": "en-US", "gl": "US", "ceid": "US:en"})


def _read_any_source(url):
    """Accept an RSS/Atom link or any normal website address.

    1. Read it as a feed.  2. If it's a web page, follow the feed link it
    advertises.  3. Otherwise get that site's headlines from Google News.
    Returns (items, how, via_google).
    """
    raw, err = None, None
    try:
        raw = _get(url)
        items = parse_feed(raw)
        if items:
            return items, "", False
    except Exception as e:
        err = e
    if raw is not None:
        alt = _discover_feed(url, raw)
        if alt and alt != url:
            try:
                items = parse_feed(_get(alt))
                if items:
                    return items, " via the site's RSS link", False
            except Exception:
                pass
    if "news.google.com" in url:
        raise err or ValueError("no headlines")
    items = parse_feed(_get(_google_site_url(url)))
    why = "site blocked the reader" if raw is None else "no RSS feed found"
    return items, f" via Google News ({why})", True


def _feed_job(feed, since, per_feed):
    name, url = feed["name"], feed["url"]
    items, how, via_google = _read_any_source(url)
    out = []
    for x in items:
        if x["published"] and x["published"] < since:
            continue
        outlet = name
        if feed.get("google_news") or via_google:
            # Google News titles end with " - Reuters"; keep the real outlet name.
            outlet = x["outlet"] or name
            x["title"] = re.sub(r"\s+-\s+[^-]{2,40}$", "", x["title"])
            x["summary"] = ""
        out.append({**x, "source": outlet, "topic": feed.get("sector", "")})
        if len(out) >= per_feed:
            break
    return out, how


def _chunks(lst, n):
    return [lst[i:i + n] for i in range(0, len(lst), n)]


def _ticker_news(tickers, since, log=print):
    """Headlines for the watchlist in a few batched requests (Yahoo limits rapid requests).

    Yahoo Finance accepts several symbols per feed. If Yahoo refuses, the same
    tickers are searched on Google News instead.
    """
    out, ok, failed = [], [], []
    stocks = [t for t in tickers]
    for group in _chunks(stocks, 8):
        syms = ",".join(YAHOO_SYMBOL.get(t, t) for t in group)
        label = f"Watchlist headlines ({group[0]}…{group[-1]})"
        got = None
        try:
            url = "https://feeds.finance.yahoo.com/rss/2.0/headline?" + urllib.parse.urlencode({"s": syms, "region": "US", "lang": "en-US"})
            got = [{**x, "source": "Yahoo Finance", "topic": "watchlist"} for x in parse_feed(_get(url))]
            ok.append(f"{label} via Yahoo ({len(got)})")
        except Exception as e:
            yerr = f"{type(e).__name__} {str(e)[:60]}"
            try:
                q = "(" + " OR ".join(f'"{t}"' for t in group if t not in NOT_A_COMPANY) + ") stock when:1d"
                url = "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": q, "hl": "en-US", "gl": "US", "ceid": "US:en"})
                got = []
                for x in parse_feed(_get(url)):
                    x["title"] = re.sub(r"\s+-\s+[^-]{2,40}$", "", x["title"])
                    got.append({**x, "summary": "", "source": x["outlet"] or "Google News", "topic": "watchlist"})
                ok.append(f"{label} via Google News, Yahoo refused ({len(got)})")
            except Exception as e2:
                failed.append(f"{label}: Yahoo {yerr}; Google News {type(e2).__name__}")
        for x in got or []:
            if x["published"] and x["published"] < since:
                continue
            hit = [t for t in group if re.search(r"\b" + re.escape(t) + r"\b", x["title"] + " " + x["summary"])]
            if hit:
                x["ticker"] = hit[0]
            out.append(x)
        time.sleep(1.5)
    return out, ok, failed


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
    feed_names = {f["name"] for f in feeds}
    with ThreadPoolExecutor(max_workers=12) as ex:
        for f in feeds:
            jobs[ex.submit(_feed_job, f, since, per_feed)] = f["name"]
        if contact:
            for t in wl:
                if t not in NOT_A_COMPANY:
                    jobs[ex.submit(_sec_job, t, since_tickers, contact)] = f"SEC {t}"
        results, ok, failed = [], [], []
        tn, tok, tfail = _ticker_news(wl, since_tickers) if wl else ([], [], [])
        results.extend(tn)
        ok.extend(tok)
        failed.extend(tfail)
        for fut, name in jobs.items():
            try:
                got, how = fut.result() if name in feed_names else (fut.result(), "")
                results.extend(got)
                ok.append(f"{name} ({len(got)}){how}")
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
    wl_re = re.compile(r"\b(" + "|".join(re.escape(t) for t in wl) + r")\b") if wl else None

    def priority(x):
        p = 0 if x.get("ticker") or (wl_re and wl_re.search(x["title"])) else 1
        return (p, -(x["published"] or now_utc).timestamp())

    items = sorted(items, key=priority)[:cap]
    items.sort(key=lambda x: x["published"] or now_utc, reverse=True)
    for i, x in enumerate(items, 1):
        x["id"] = f"n{i}"
    return items, {"worked": ok, "failed": failed}


# ------------------------------------------------------------ market numbers
# Symbols on Stooq, the backup price source when Yahoo refuses (common from GitHub's servers).
STOOQ = {"Nasdaq": "^ndq", "S&P 500": "^spx", "SMH": "smh.us", "QQQ": "qqq.us", "US10Y": "10usy.b",
         "Gold": "xauusd", "BTCUSD": "btcusd", "ETHUSD": "ethusd"}


class Refused(Exception):
    pass


def _yahoo(sym):
    q = urllib.parse.quote(sym)
    last_err = None
    for host in ("query1", "query2"):
        try:
            raw = json.loads(_get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{q}?range=5d&interval=1d", timeout=15))
            res = raw["chart"]["result"][0]
            price = res["meta"].get("regularMarketPrice")
            closes = [c for c in (res.get("indicators", {}).get("quote", [{}])[0].get("close") or []) if c is not None]
            prev = closes[-2] if len(closes) >= 2 else res["meta"].get("chartPreviousClose")
            if price is None or not prev:
                raise ValueError("no price")
            return {"price": float(price), "prev": float(prev), "pct": (float(price) - float(prev)) / float(prev) * 100}
        except urllib.error.HTTPError as e:
            last_err = Refused(str(e)) if e.code == 429 else e
        except Exception as e:
            last_err = e
    raise last_err


def _stooq(name):
    sym = STOOQ.get(name) or (name.lower().replace("-", ".") + ".us")
    d2 = dt.date.today()
    d1 = d2 - dt.timedelta(days=12)
    url = f"https://stooq.com/q/d/l/?s={urllib.parse.quote(sym)}&i=d&d1={d1:%Y%m%d}&d2={d2:%Y%m%d}"
    rows = [r.split(",") for r in _get(url, timeout=15).decode("utf-8", "replace").strip().splitlines()[1:]]
    closes = [float(r[4]) for r in rows if len(r) >= 5 and r[4] not in ("", "N/D")]
    if len(closes) < 2:
        raise ValueError("no data")
    price, prev = closes[-1], closes[-2]
    return {"price": price, "prev": prev, "pct": (price - prev) / prev * 100}


def _coingecko_btc():
    raw = json.loads(_get("https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd&include_24hr_change=true", timeout=15))
    p, ch = raw["bitcoin"]["usd"], raw["bitcoin"]["usd_24h_change"]
    return {"price": float(p), "prev": float(p) / (1 + ch / 100), "pct": float(ch)}


def collect_market(cfg, log=print):
    """Prices, one request at a time (Yahoo blocks bursts). Backups: Stooq, then CoinGecko for Bitcoin."""
    extra = {"^IXIC": "Nasdaq", "^GSPC": "S&P 500", "SMH": "SMH", "QQQ": "QQQ", "^TNX": "US10Y", "GC=F": "Gold"}
    syms = {YAHOO_SYMBOL.get(t, t): t for t in cfg["watchlist"]}
    if not cfg["watchlist"]:  # no watchlist yet: price some big companies for the movers chart
        for s in cfg.get("market_movers_extra", []):
            syms.setdefault(s, s)
    for s, n in extra.items():
        syms.setdefault(s, n)
    data, src = {}, {}
    yahoo_ok, refusals = True, 0
    for s, name in syms.items():
        if yahoo_ok:
            try:
                data[name] = _yahoo(s)
                src[name] = "Yahoo"
                time.sleep(0.4)
                continue
            except Refused:
                refusals += 1
                if refusals >= 3:
                    yahoo_ok = False
                    log("  Yahoo Finance is refusing price requests; switching to the backup source (Stooq).")
            except Exception:
                pass
        try:
            data[name] = _stooq(name)
            src[name] = "Stooq"
            time.sleep(0.3)
        except Exception:
            pass
    if "BTCUSD" in syms.values() and "BTCUSD" not in data:
        try:
            data["BTCUSD"] = _coingecko_btc()
            src["BTCUSD"] = "CoinGecko"
        except Exception:
            pass
    missing = [n for n in syms.values() if n not in data]
    used = sorted(set(src.values()))
    log(f"Prices: {len(data)} found ({', '.join(used) or 'no source'}), {len(missing)} missing{(' (' + ', '.join(missing) + ')') if missing else ''}.")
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


def build_movers(m, watchlist, n=10, fallback=()):
    """Biggest moves among your watchlist (or, with no watchlist, among the big caps in config)."""
    names = set(watchlist) or set(fallback)
    rows = [(k, v["pct"]) for k, v in m.items() if k in names]
    rows = sorted(rows, key=lambda r: -abs(r[1]))[:n]
    return [{"ticker": k, "pct": round(p, 1)} for k, p in sorted(rows, key=lambda r: -r[1])]


def market_table(m):
    """Short text table of prices for the AI to read."""
    lines = [f"{k}: {v['price']:,.2f} ({_signed(v['pct'])} vs previous close)" for k, v in sorted(m.items())]
    return "\n".join(lines) or "(no prices available this run)"
