"""Make (or update) the news brief, then build the web page.

GitHub runs this every 10 minutes on weekdays and hourly at weekends. It decides by itself whether it is
time for the full pre-market roundup, an hourly update, or nothing.

Each run: collect.py gathers news from free feeds and prices, then ONE AI
request ranks, summarizes and translates them. The AI never searches the web,
which keeps it inside Gemini's free tier.

Settings come from:
  GitHub variable BRIEF_CONFIG your settings, saved by the Save button on the Settings page
  config.json                  starter settings, used when BRIEF_CONFIG is empty (and to fill gaps)
  prompt/rules.md              the rulebook the AI follows
  GitHub secret  AI_API_KEY    your key; the provider is detected from it
  GitHub variable AI_PROVIDER  optional: anthropic / openai / gemini
  GitHub variable AI_MODEL     optional: a specific model name
  GitHub variable WATCHLIST_URL  optional: shared TradingView watchlist link
  watchlist.csv                optional: a Yahoo Finance watchlist export
  GitHub variable SEC_CONTACT_EMAIL  optional: turns on SEC filings (SEC asks for a contact email)
  GitHub secrets TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID   optional phone alerts

Run by hand:
  python app/generate.py --mode roundup        (ignores the clock)
  AI_PROVIDER=mock python app/generate.py --mode roundup   (no key, sample data)
"""

import argparse
import re
import datetime as dt
import json
import os
import sys
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from collect import build_figures, build_movers, collect_market, collect_news, market_table  # noqa: E402
from providers import DEFAULT_MODELS, ask, detect_provider, extract_json  # noqa: E402
from render import render  # noqa: E402
from watchlist import get_watchlist  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
NY = ZoneInfo("America/New_York")

# US stock market (NYSE) full-day holidays. Update this list once a year.
# Source: NYSE holiday calendar. 2027 dates are my reading of the calendar; double-check them.
HOLIDAYS = {
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19",
    "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25",
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18",
    "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
}

AR_DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
AR_MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
CITY = {"Asia/Riyadh": ("Riyadh", "الرياض"), "Asia/Dubai": ("Dubai", "دبي"), "Asia/Kuwait": ("Kuwait", "الكويت"),
        "Asia/Qatar": ("Doha", "الدوحة"), "Africa/Cairo": ("Cairo", "القاهرة"), "Europe/London": ("London", "لندن"),
        "America/New_York": ("New York", "نيويورك"), "UTC": ("UTC", "UTC")}


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


DEFAULT_SCHEDULE = {
    "roundup_time_new_york": "08:30", "trading_hours_new_york": ["09:30", "16:00"],
    "check_every_minutes_trading": 10, "check_every_minutes_other": 60, "min_new_headlines": 1,
    "max_ai_calls_per_day": 60, "alerts_only_between_new_york": ["09:30", "16:00"],
}


def load_config():
    """Your saved settings (GitHub variable BRIEF_CONFIG), with config.json filling any gaps.

    BRIEF_CONFIG is written by the Save button on the Settings page. GitHub
    variables are not copied when someone makes their own copy of a template
    repository, so your personal settings stay yours, and config.json stays a
    neutral starting point for everyone else.
    """
    base = load_json(os.path.join(ROOT, "config.json"), {}) or {}
    raw = (os.environ.get("BRIEF_CONFIG") or "").strip()
    cfg, src = base, "config.json (starter settings)"
    if raw:
        try:
            cfg = json.loads(raw)
            if not isinstance(cfg, dict):
                raise ValueError("not an object")
            src = "your saved settings (BRIEF_CONFIG)"
        except ValueError as e:
            print(f"WARNING: the saved settings (BRIEF_CONFIG) are not valid ({e}). Using config.json instead.")
            cfg = base
    for k, v in base.items():
        cfg.setdefault(k, v)
    cfg["schedule"] = {**DEFAULT_SCHEDULE, **(base.get("schedule") or {}), **(cfg.get("schedule") or {})}
    cfg.setdefault("watchlist", [])
    print(f"Settings: {src}")
    return cfg


def hm(s):
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def is_trading_day(d):
    return d.weekday() < 5 and d.isoformat() not in HOLIDAYS


# US stock sessions, New York time. From Sunday 6 Dec 2026 Nasdaq and NYSE Arca
# trade 23 hours a day, 5 days a week (Nasdaq notice ETA2026-46):
#   overnight 9 PM-4 AM, pre-market 4-9:30 AM, regular 9:30 AM-4 PM,
#   after-hours 4-8 PM, break 8-9 PM. The week runs Sunday 9 PM to Friday 8 PM.
SESSIONS = {
    "overnight": ("Overnight session", "الجلسة الليلية"),
    "pre": ("Pre-market", "ما قبل الافتتاح"),
    "regular": ("Market open", "السوق مفتوح"),
    "after": ("After-hours", "ما بعد الإغلاق"),
    "break": ("Short break before the overnight session", "استراحة قصيرة قبل الجلسة الليلية"),
    "closed": ("Market closed", "السوق مغلق"),
}


def market_session(now_ny):
    """Which US trading session is running now: overnight, pre, regular, after, break or closed."""
    d, mins = now_ny.date(), now_ny.hour * 60 + now_ny.minute
    nxt = d + dt.timedelta(days=1)
    if mins >= 21 * 60:  # 9 PM onward: overnight trading for the next trading day
        return "overnight" if is_trading_day(nxt) else "closed"
    if not is_trading_day(d):
        return "closed"
    if mins < 4 * 60:
        return "overnight"
    if mins < 9 * 60 + 30:
        return "pre"
    if mins < 16 * 60:
        return "regular"
    if mins < 20 * 60:
        return "after"
    return "break" if is_trading_day(nxt) else "closed"


def in_trading_hours(now_ny, cfg):
    lo, hi = (hm(x) for x in cfg["schedule"].get("trading_hours_new_york", ["09:30", "16:00"]))
    return lo <= now_ny.hour * 60 + now_ny.minute <= hi


def decide_mode(now_ny, cfg, prev, requested):
    """Return 'roundup', 'update' or None (nothing to do).

    GitHub starts this every 10 minutes on weekdays. It does the pre-market
    roundup once a day, checks for new headlines every 10 minutes during US
    trading hours, and once an hour the rest of the day. An AI request is
    only sent when there are new headlines (checked later in main()).
    """
    if requested in ("roundup", "update"):
        return requested
    today = now_ny.date().isoformat()
    sched = cfg["schedule"]
    if now_ny.weekday() >= 5 or today in HOLIDAYS:
        # Market closed (weekend or holiday): still check for news, once an hour.
        last = prev.get("checked_at") or prev.get("updated_at")
        every = sched.get("check_every_minutes_closed", 60)
        if last:
            age = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(last)).total_seconds() / 60
            if age < every - 5:
                print(f"US market closed today ({today}). Last check {age:.0f} min ago; checking hourly. Nothing to do.")
                return None
        print(f"US market closed today ({today}); hourly news check.")
        return "update"
    minutes = now_ny.hour * 60 + now_ny.minute
    roundup_done = prev.get("roundup_date") == today
    # Cron jobs on GitHub can start late, so allow from 30 min before the set time.
    if not roundup_done and minutes >= hm(sched["roundup_time_new_york"]) - 30:
        return "roundup"
    trading = in_trading_hours(now_ny, cfg)
    every = sched.get("check_every_minutes_trading", 10) if trading else sched.get("check_every_minutes_other", 60)
    if not trading and every >= 60 and now_ny.minute >= 10:
        print("Outside US trading hours: checking once an hour, at the top of the hour. Nothing to do.")
        return None
    last = prev.get("checked_at") or prev.get("updated_at")
    if last:
        age = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(last)).total_seconds() / 60
        if age < every - 3:
            print(f"Last check {age:.0f} min ago; next check due after {every} min. Nothing to do.")
            return None
    return "update"


STATE_PATH = os.path.join(ROOT, "state", "state.json")


def sources_table(cfg):
    """Rows for 'Sources this brief draws on': the feeds you have switched on."""
    known = cfg.get("trusted_sources", [])
    sec = {x["key"]: x for x in cfg.get("sectors", [])}
    on = {k for k, x in sec.items() if x.get("on", True)}
    rows, done = [], set()
    for f in cfg.get("feeds", []):
        if not f.get("on", True) or (on and f.get("sector") not in on):
            continue
        base = f["name"].split(" (")[0]
        for word in (" Top News", " Technology", " Finance", " Tech", " Markets", " Market Pulse"):
            base = base.replace(word, "")
        if base in done:
            continue
        done.add(base)
        k = next((t for t in known if t["name"].lower().startswith(base.lower()) or base.lower() in t["name"].lower()), None)
        s = sec.get(f.get("sector"), {})
        why = k["why"] if k else {"en": s.get("en", ""), "ar": s.get("ar", "")}
        if "(headlines)" in f["name"]:
            access = {"en": "Headlines only (paywall)", "ar": "العناوين فقط (اشتراك مدفوع)"}
        else:
            access = {"en": "Free feed", "ar": "مصدر مجاني"}
        rows.append({"name": base, "why": why, "access": access})
    rows.append({"name": "Yahoo Finance", "why": {"en": "Prices, and headlines and press releases for each watchlist stock", "ar": "الأسعار، والعناوين والبيانات الصحفية لكل سهم في قائمتك"},
                 "access": {"en": "Free", "ar": "مجاني"}})
    if os.environ.get("SEC_CONTACT_EMAIL"):
        rows.append({"name": "SEC EDGAR", "why": {"en": "Official company filings (8-K)", "ar": "إفصاحات الشركات الرسمية (8-K)"},
                     "access": {"en": "Free", "ar": "مجاني"}})
    return rows


def sectors_on(cfg):
    return [x for x in cfg.get("sectors", []) if x.get("on", True)]


def item_key(x):
    return re.sub(r"[^a-z0-9]", "", x["title"].lower())[:70]


def fmt_clock(t, ar=False):
    h = t.hour % 12 or 12
    if ar:
        return f"{h}:{t.minute:02d} {'صباحاً' if t.hour < 12 else 'مساءً'}"
    return f"{h}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def build_prompt(cfg, items, market, now_ny, now_local, tz_name):
    with open(os.path.join(ROOT, "prompt", "rules.md"), encoding="utf-8") as f:
        rules = f.read()
    secs = sectors_on(cfg)
    names = [x["en"] for x in secs] or ["Markets and the economy"]
    rules = rules.replace("{{SECTORS}}", ", ".join(names)).replace(
        "{{SECTOR_LIST}}", ", ".join(x["en"] for x in secs if x.get("key") not in ("markets", "tech")) or "the other followed sectors")
    notes = cfg.get("watchlist_notes", {})
    tz = ZoneInfo(tz_name)
    lines = []
    for x in items:
        when = fmt_clock(x["published"].astimezone(tz)) if x["published"] else "--"
        tag = f" [{x['ticker']}]" if x.get("ticker") else ""
        summ = f" | {x['summary']}" if x.get("summary") else ""
        lines.append(f"{x['id']} | {when} | {x['source']}{tag} | {x['title']}{summ}")
    ctx = [
        "## Right now",
        f"- New York time: {now_ny:%A %d %B %Y}, {fmt_clock(now_ny)}",
        f"- US market right now: {SESSIONS[market_session(now_ny)][0]} (US stocks trade 23 hours a day on weekdays: "
        "overnight 9 PM-4 AM, pre-market 4-9:30 AM, regular 9:30 AM-4 PM, after-hours 4-8 PM, New York time). "
        "When a price move happened outside regular hours, say which session.",
        f"- Times below are {tz_name} time (now {fmt_clock(now_local)}). Write any time of day in 12-hour form (5:30 PM), never 24-hour.",
        f"- Watchlist, in this order: {', '.join(cfg['watchlist'])}",
    ]
    if notes:
        ctx.append("- Watchlist notes: " + "; ".join(f"{k}: {v}" for k, v in notes.items()))
    ctx += ["", "## Market prices", market_table(market), "", f"## News items ({len(items)})", *lines]
    return rules + "\n\n" + "\n".join(ctx)


SHAPE_KEYS = ["headline", "lede", "latest", "watchlist", "stories", "also_noted", "all_news", "upcoming", "summary", "footer"]


# Company names, so a headline that says "Tesla" counts as TSLA news. Add your
# own in settings as "watchlist_names": {"TICKER": ["Name", "Other name"]}.
NAMES = {
    "TSLA": ["Tesla"], "AAPL": ["Apple", "iPhone"], "META": ["Meta Platforms", "Meta", "Facebook", "Instagram"],
    "AMZN": ["Amazon", "AWS"], "NVDA": ["Nvidia"], "MSFT": ["Microsoft"], "GOOG": ["Alphabet", "Google"],
    "GOOGL": ["Alphabet", "Google"], "AVGO": ["Broadcom"], "RKLB": ["Rocket Lab"], "PLTR": ["Palantir"],
    "AMD": ["AMD", "Advanced Micro Devices"], "MARA": ["MARA Holdings", "Marathon Digital"], "HYMC": ["Hycroft"],
    "ARM": ["Arm Holdings"], "IONQ": ["IonQ"], "SOFI": ["SoFi"], "ENPH": ["Enphase"], "ASML": ["ASML"],
    "SPCX": ["SpaceX"], "BTCUSD": ["Bitcoin", "BTC"], "ETHUSD": ["Ether", "Ethereum"], "TSM": ["TSMC", "Taiwan Semiconductor"],
    "INTC": ["Intel"], "NFLX": ["Netflix"], "ORCL": ["Oracle"], "CRM": ["Salesforce"], "COIN": ["Coinbase"],
    "MSTR": ["MicroStrategy", "Strategy Inc"], "JPM": ["JPMorgan"], "XOM": ["Exxon"], "SMCI": ["Super Micro"],
}


def ticker_matcher(cfg):
    """Return a function: news item -> list of watchlist tickers it is about."""
    extra = cfg.get("watchlist_names") or {}
    pats = []
    for t in cfg.get("watchlist") or []:
        words = [t] + list(NAMES.get(t, [])) + list(extra.get(t, []))
        if t.endswith("USD") and len(t) > 3:
            words.append(t[:-3])
        rx = re.compile(r"(?<![A-Za-z0-9])(" + "|".join(re.escape(w) for w in words if w) + r")(?![A-Za-z0-9])")
        pats.append((t, rx))

    def match(x):
        found = [x["ticker"]] if x.get("ticker") else []
        text = x.get("title", "") + " " + (x.get("summary") or "")
        found += [t for t, rx in pats if t not in found and rx.search(text)]
        return found
    return match


HISTORY_PATH = os.path.join(ROOT, "site", "history.json")
HISTORY_DAYS = 30


def update_history(path, all_news, keep_days=HISTORY_DAYS, per_ticker=200, reset=False):
    """Keep each watchlist stock's news for 30 days, so its page can be filtered by date."""
    hist = {} if reset else (load_json(path, {}) or {})
    stocks = hist.get("stocks", {}) if isinstance(hist.get("stocks"), dict) else {}
    for a in all_news:
        url = (a.get("sources") or [{}])[0].get("url", "")
        if not a.get("tickers") or not url or not a.get("date"):
            continue
        row = {"date": a["date"], "time": a.get("time", ""), "score": a.get("score"), "text": a["text"], "sources": a["sources"]}
        for t in a["tickers"]:
            lst = stocks.setdefault(t, [])
            old = next((r for r in lst if (r.get("sources") or [{}])[0].get("url") == url), None)
            if old:
                old["score"] = row["score"] or old.get("score")
                if row["text"].get("ar") and row["text"]["ar"] != row["text"]["en"]:
                    old["text"] = row["text"]
            else:
                lst.append(dict(row))
    cutoff = (dt.date.today() - dt.timedelta(days=keep_days)).isoformat()
    for t in list(stocks):
        lst = sorted((r for r in stocks[t] if r.get("date", "") >= cutoff), key=lambda r: r["date"] + r.get("time", ""), reverse=True)
        if lst:
            stocks[t] = lst[:per_ticker]
        else:
            del stocks[t]
    out = {"days": keep_days, "stocks": stocks}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    return out


def score_of(v):
    """A whole number from 1 to 10, or None if the AI didn't give a usable score."""
    try:
        return max(1, min(10, int(round(float(v)))))
    except (TypeError, ValueError):
        return None


def bi(o):
    if isinstance(o, str):
        return {"en": o, "ar": o}
    if not isinstance(o, dict):
        return {"en": "", "ar": ""}
    return {"en": str(o.get("en") or o.get("ar") or ""), "ar": str(o.get("ar") or o.get("en") or "")}


def make_sourcer(items):
    """Turn the ids the AI cites into real outlet names and links. Unknown ids are dropped."""
    by_id = {x["id"]: x for x in items}

    def sources(lst):
        out = []
        for s in lst or []:
            if isinstance(s, str) and s in by_id:
                x = by_id[s]
                out.append({"name": x["source"], "url": x["link"]})
            elif isinstance(s, dict) and s.get("name"):  # sample data format
                url = str(s.get("url") or "")
                out.append({"name": str(s["name"]), "url": url if url.startswith(("http://", "https://")) else ""})
        uniq = []
        for o in out:
            if o not in uniq:
                uniq.append(o)
        return uniq
    return sources, by_id


def normalise(b, cfg, items, market, tz_name):
    """Fill gaps so the page never breaks, attach real links, and force the watchlist into your order."""
    sources, by_id = make_sourcer(items)
    tz = ZoneInfo(tz_name)
    n = {k: bi(b.get(k)) for k in ("headline", "lede", "summary", "footer")}
    # Importance score for every collected item, so nothing is dropped from the page.
    scored = {}
    for a in b.get("all_news") or []:
        if isinstance(a, dict) and a.get("id") in by_id:
            scored[a["id"]] = (score_of(a.get("score")), str(a.get("ar") or ""))
    n["all_news"] = []
    about = ticker_matcher(cfg)
    for x in items:
        sc, ar = scored.get(x["id"], (None, ""))
        loc = x["published"].astimezone(tz) if x["published"] else None
        when, day = (loc.strftime("%H:%M"), loc.strftime("%Y-%m-%d")) if loc else ("", "")
        n["all_news"].append({"score": sc, "time": when, "date": day, "tickers": about(x), "text": {"en": x["title"], "ar": ar or x["title"]},
                              "sources": [{"name": x["source"], "url": x["link"]}]})
    if not items:  # sample data: items are already written out
        for a in b.get("all_news") or []:
            if isinstance(a, dict) and isinstance(a.get("text"), dict):
                n["all_news"].append({"score": score_of(a.get("score")), "time": str(a.get("time", ""))[:5],
                                      "date": str(a.get("date") or dt.datetime.now(tz).date().isoformat()),
                                      "tickers": about({"title": bi(a.get("text"))["en"]}),
                                      "text": bi(a.get("text")), "sources": sources(a.get("sources"))})
    n["all_news"].sort(key=lambda a: a.get("date", "") + a["time"], reverse=True)
    n["all_news"].sort(key=lambda a: -(a["score"] or 0))
    if items:
        print(f"Scored {len(scored)} of {len(items)} items.")
    n["latest"] = []
    for x in b.get("latest") or []:
        if not isinstance(x, dict):
            continue
        it = by_id.get(x.get("id"))
        if it:
            loc = it["published"].astimezone(tz) if it["published"] else None
            when, day = (loc.strftime("%H:%M"), loc.strftime("%Y-%m-%d")) if loc else ("", "")
            n["latest"].append({"time": when, "date": day, "alert": bool(x.get("alert")), "text": bi(x.get("text")),
                                "score": scored.get(it["id"], (score_of(x.get("score")),))[0],
                                "sources": [{"name": it["source"], "url": it["link"]}], "link": it["link"]})
        elif x.get("time"):  # sample data format
            n["latest"].append({"time": str(x["time"])[:5], "alert": bool(x.get("alert")), "text": bi(x.get("text")),
                                "score": score_of(x.get("score")), "sources": sources(x.get("sources")),
                                "link": x.get("link") or next((o["url"] for o in sources(x.get("sources")) if o["url"]), "")})
    by = {str(w.get("ticker", "")).upper(): w for w in b.get("watchlist") or [] if isinstance(w, dict)}
    n["watchlist"] = []
    for t in cfg["watchlist"]:
        w = by.get(t)
        if w:
            n["watchlist"].append({"ticker": t, "text": bi(w.get("text")), "sources": sources(w.get("sources"))})
        else:
            n["watchlist"].append({"ticker": t, "text": {"en": "No update in this run.", "ar": "لا يوجد تحديث في هذه الدورة."}, "sources": []})
    n["stories"] = [
        {"score": score_of(s.get("score")), "title": bi(s.get("title")), "body": bi(s.get("body")), "why": bi(s.get("why")),
         "label": s.get("label") if s.get("label") in ("single-source", "unconfirmed") else "confirmed",
         "sources": sources(s.get("sources"))}
        for s in b.get("stories") or [] if isinstance(s, dict)
    ]
    n["also_noted"] = [
        {"score": score_of(s.get("score")), "title": bi(s.get("title")), "body": bi(s.get("body")), "sources": sources(s.get("sources"))}
        for s in b.get("also_noted") or [] if isinstance(s, dict)
    ]
    n["upcoming"] = [{"when": bi(c.get("when")), "what": bi(c.get("what"))} for c in b.get("upcoming") or [] if isinstance(c, dict)]
    # Numbers come from price data, not from the AI.
    if market:
        n["figures"] = build_figures(market)
        n["movers"] = build_movers(market, cfg["watchlist"], fallback=cfg.get("market_movers_extra", []))
    else:  # no prices this run (or sample data): keep whatever the sample has
        n["figures"] = b.get("figures") or []
        n["movers"] = b.get("movers") or []
    return n


def headlines_only(prev, items, cfg, now_ny):
    """A brief built without the AI: keeps today's earlier AI work, adds the fresh headlines."""
    today = now_ny.date().isoformat()
    upd = prev.get("updated_at") or ""
    same_day = bool(upd) and dt.datetime.fromisoformat(upd).astimezone(NY).date().isoformat() == today
    known = {a.get("text", {}).get("en"): a for a in prev.get("all_news", []) if isinstance(a, dict)}
    data = {"all_news": [{"id": x["id"], "score": (known.get(x["title"]) or {}).get("score"),
                          "ar": (known.get(x["title"]) or {}).get("text", {}).get("ar", "")} for x in items]}
    fresh = [{"id": x["id"], "alert": False, "text": {"en": x["title"], "ar": x["title"]}}
             for x in items if x["title"] not in known][:12]
    if same_day and prev.get("headline"):
        for k in ("headline", "lede", "stories", "also_noted", "watchlist", "upcoming", "summary", "footer", "figures", "movers"):
            data[k] = prev.get(k)
        old_links = {s.get("url") for x in prev.get("latest", []) for s in x.get("sources", [])}
        by_id = {x["id"]: x for x in items}
        data["latest"] = [f for f in fresh if by_id[f["id"]]["link"] not in old_links] + prev.get("latest", [])
        return data
    data["headline"] = {"en": "Today's headlines", "ar": "عناوين اليوم"}
    data["lede"] = {"en": "AI summaries are not ready yet. These are the newest headlines from your sources.",
                    "ar": "ملخصات الذكاء الاصطناعي غير جاهزة بعد. هذه أحدث العناوين من مصادرك."}
    data["latest"] = fresh
    wl = []
    for t in cfg["watchlist"]:
        x = next((i for i in items if i.get("ticker") == t), None)
        if x:
            wl.append({"ticker": t, "text": {"en": x["title"], "ar": x["title"]}, "sources": [x["id"]]})
        else:
            wl.append({"ticker": t, "text": {"en": "No headline found yet today.", "ar": "لا توجد عناوين بعد اليوم."}, "sources": []})
    data["watchlist"] = wl
    return data


def merge_latest(new, prev_latest):
    """Keep earlier items from today that the AI didn't pick again, so 'Latest' only grows."""
    seen = {(x.get("link") or x["time"] + x["text"]["en"]) for x in new}
    kept = [x for x in prev_latest or [] if (x.get("link") or x.get("time", "") + x.get("text", {}).get("en", "")) not in seen]
    return (new + kept)[:40]


def telegram(text):
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return
    data = urllib.parse.urlencode({"chat_id": chat, "text": text[:4000], "disable_web_page_preview": "true"}).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data, timeout=20)
        print("Telegram message sent.")
    except Exception as e:
        print(f"Telegram failed: {e}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="auto", choices=["auto", "roundup", "update"])
    args = ap.parse_args()

    cfg = load_config()
    brief_path = os.path.join(ROOT, "site", "brief.json")
    prev = load_json(brief_path, {}) or {}
    # A fresh copy of someone else's repository starts clean: don't carry over their page or history.
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    fresh_copy = bool(repo and prev.get("repo") and prev["repo"] != repo)
    if fresh_copy:
        print(f"This is a new copy ({repo}); starting a fresh page.")
        prev = {}

    now_utc = dt.datetime.now(dt.timezone.utc)
    now_ny = now_utc.astimezone(NY)
    tz_name = cfg.get("display_timezone") or "America/New_York"
    now_local = now_utc.astimezone(ZoneInfo(tz_name))

    mode = decide_mode(now_ny, cfg, prev, args.mode)
    if not mode:
        return
    if mode == "update" and not prev.get("headline"):
        mode = "roundup"  # nothing to update yet

    cfg["watchlist"], wl_source = get_watchlist(cfg)

    api_key = os.environ.get("AI_API_KEY", "")
    provider = detect_provider(api_key, os.environ.get("AI_PROVIDER", ""))
    model = (os.environ.get("AI_MODEL") or "").strip() or DEFAULT_MODELS[provider]
    print(f"Mode: {mode} | AI: {provider} / {model}")

    # 1. Collect news from free sources (no AI involved).
    items, report = collect_news(cfg, now_utc)
    print(f"News items collected: {len(items)}")
    if not items and provider != "mock":
        raise SystemExit("No news could be collected from any source. The old page is kept.")

    # 2. Only call the AI when there is something new (saves the free quota).
    state = {} if fresh_copy else (load_json(STATE_PATH, {}) or {})
    seen = set(state.get("seen", []))
    new = [x for x in items if item_key(x) not in seen]
    today = now_ny.date().isoformat()
    calls = state.get("ai_calls", {})
    calls_today = calls.get("count", 0) if calls.get("date") == today else 0
    cap = cfg["schedule"].get("max_ai_calls_per_day", 60)
    forced = args.mode in ("roundup", "update")
    if mode == "update" and not forced and provider != "mock":
        if len(new) < cfg["schedule"].get("min_new_headlines", 1):
            print(f"No new headlines since the last update ({len(items)} checked). No AI request needed.")
            return
        if calls_today >= cap:
            print(f"Daily AI limit reached ({calls_today}/{cap}). Skipping until tomorrow; the page stays as it is.")
            return
    print(f"New headlines since last update: {len(new)}")
    market = collect_market(cfg)

    # 3. One request: the AI ranks, summarizes and translates.
    prompt = build_prompt(cfg, items, market, now_ny, now_local, tz_name)
    print(f"Prompt size: about {len(prompt) // 4:,} tokens")
    ai_ok = True
    try:
        raw, used_model = ask(provider, prompt, model, api_key)
        try:
            data = extract_json(raw)
        except Exception as e:
            print(f"Reply was not clean JSON ({e}); asking the AI to fix its format.")
            fix = ("Turn the following text into ONE valid JSON object with exactly these keys: "
                   + ", ".join(SHAPE_KEYS) + ". Keep all content and ids as they are. Reply with JSON only.\n\n" + raw)
            raw, used_model = ask(provider, fix, used_model, api_key)
            data = extract_json(raw)
    except Exception as e:
        # Don't leave the page stale: publish the fresh headlines, and try the AI again next check.
        print(f"AI unavailable ({str(e)[:200]}).")
        print("Publishing the latest headlines without AI summaries. The next check will try the AI again.")
        ai_ok = False
        used_model = f"{model} (unavailable this update)"
        data = headlines_only(prev, items, cfg, now_ny)

    brief = normalise(data, cfg, items, market, tz_name)
    if mode == "update":
        brief["latest"] = merge_latest(brief["latest"], prev.get("latest"))
    model = used_model
    stamp = fmt_clock(now_local)
    brief["movers_note"] = {
        "en": f"Prices at {stamp} {tz_name.split('/')[-1].replace('_', ' ')} time, against the previous close (Yahoo Finance, or Stooq as backup). They move during the day.",
        "ar": f"الأسعار عند {fmt_clock(now_local, True)} بتوقيت {CITY.get(tz_name, ('', tz_name))[1]}، مقارنة بالإغلاق السابق (من Yahoo Finance أو Stooq كمصدر احتياطي)، وتتغير خلال اليوم.",
    }
    brief["feeds_report"] = report
    if not ai_ok:
        brief["notice"] = {
            "en": "The AI was busy at the last update, so the newest headlines below are shown without summaries or scores. They'll be added at the next successful update.",
            "ar": "كان الذكاء الاصطناعي مشغولاً عند آخر تحديث، لذلك تظهر أحدث العناوين أدناه دون ملخصات أو درجات أهمية، وستُضاف عند التحديث الناجح التالي.",
        }

    city_en, city_ar = CITY.get(tz_name, (tz_name.split("/")[-1].replace("_", " "), tz_name))
    d = now_local
    brief.update({
        "title": cfg.get("title"),
        "date_line": {
            "en": f"{d:%A} {d.day} {d:%B %Y} · This page updates through the day as important news lands; all times are {city_en} time",
            "ar": f"{AR_DAYS[d.weekday()]} {d.day} {AR_MONTHS[d.month - 1]} {d.year} · تُحدَّث هذه الصفحة على مدار اليوم عند وصول أخبار مهمة، وجميع الأوقات بتوقيت {city_ar}",
        },
        "last_updated": {
            "en": f"Last updated {d:%a} {d.day} {d:%b %Y}, {fmt_clock(d)} {city_en} time",
            "ar": f"آخر تحديث {AR_DAYS[d.weekday()]} {d.day} {AR_MONTHS[d.month - 1]} {d.year}، {fmt_clock(d, True)} بتوقيت {city_ar}",
        },
        "made_by": f"{provider} / {model}",
        "trusted_sources": cfg.get("trusted_sources", []),
        "roundup_date": now_ny.date().isoformat() if (mode == "roundup" and ai_ok) else prev.get("roundup_date"),
        "updated_at": now_utc.isoformat(timespec="seconds"),
        "checked_at": now_utc.isoformat(timespec="seconds"),
        "mode": mode,
        "watchlist_source": wl_source,
        "session": dict(zip(("en", "ar"), SESSIONS[market_session(now_ny)])),
        "sources_table": sources_table(cfg),
        "setup_needed": cfg.get("setup_done") is False,
        "repo": repo or prev.get("repo", ""),
        "movers_from_watchlist": bool(cfg["watchlist"]),
    })

    os.makedirs(os.path.dirname(brief_path), exist_ok=True)
    with open(brief_path, "w", encoding="utf-8") as f:
        json.dump(brief, f, ensure_ascii=False, indent=1)
    print("wrote", render(brief))
    try:
        h = update_history(HISTORY_PATH, brief.get("all_news", []), reset=fresh_copy)
        print(f"Stock news history: {sum(len(v) for v in h['stocks'].values())} items for {len(h['stocks'])} stocks.")
    except Exception as e:
        print(f"Could not update the stock news history ({e}).")
    if ai_ok:  # only mark headlines as handled once the AI has actually summarized them
        keys = [item_key(x) for x in items]
        state = {"seen": (keys + [k for k in state.get("seen", []) if k not in set(keys)])[:3000],
                 "ai_calls": {"date": today, "count": calls_today + 1}}
        os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
        with open(STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(state, f)
        print(f"AI requests today: {calls_today + 1} of {cap} allowed.")
    else:
        return  # page published with headlines; no phone alerts without AI judgement

    # Phone notifications (optional): roundup summary, and alerts in US trading hours only.
    if mode == "roundup":
        telegram("Pre-market brief\n" + brief["summary"]["en"])
    lo, hi = (hm(x) for x in cfg["schedule"]["alerts_only_between_new_york"])
    if lo <= now_ny.hour * 60 + now_ny.minute <= hi:
        old = {(x.get("time"), x.get("text", {}).get("en")) for x in prev.get("latest") or []}
        for x in brief["latest"]:
            if x["alert"] and (x["time"], x["text"]["en"]) not in old:
                link = x.get("link") or next((s["url"] for s in x["sources"] if s["url"]), "")
                hh, mm = (int(v) for v in x["time"].split(":")) if re.fullmatch(r"\d{1,2}:\d{2}", x["time"] or "") else (None, None)
                when = fmt_clock(dt.time(hh, mm)) if hh is not None else x["time"]
                telegram(f"Alert {when}: {x['text']['en']}\n{link}")


if __name__ == "__main__":
    main()
