"""Make (or update) the news brief, then build the web page.

GitHub runs this every hour on weekdays. It decides by itself whether it is
time for the full pre-market roundup, an hourly update, or nothing.

Settings come from:
  config.json                  watchlist, schedule, trusted sources
  prompt/rules.md              the rulebook the AI follows
  GitHub secret  AI_API_KEY    your key; the provider is detected from it
  GitHub variable AI_PROVIDER  optional: anthropic / openai / gemini
  GitHub variable AI_MODEL     optional: a specific model name
  GitHub variable WATCHLIST_URL  optional: shared TradingView watchlist link
  watchlist.csv                optional: a Yahoo Finance watchlist export
  GitHub secrets TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID   optional phone alerts

Run by hand:
  python app/generate.py --mode roundup        (ignores the clock)
  AI_PROVIDER=mock python app/generate.py --mode roundup   (no key, sample data)
"""

import argparse
import datetime as dt
import json
import os
import sys
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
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
CITY = {"Asia/Riyadh": ("Riyadh", "الرياض")}


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def hm(s):
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def decide_mode(now_ny, cfg, prev, requested):
    """Return 'roundup', 'update' or None (nothing to do)."""
    if requested in ("roundup", "update"):
        return requested
    today = now_ny.date().isoformat()
    if now_ny.weekday() >= 5 or today in HOLIDAYS:
        print(f"US market closed today ({today}); nothing to do.")
        return None
    sched = cfg["schedule"]
    minutes = now_ny.hour * 60 + now_ny.minute
    roundup_done = prev.get("roundup_date") == today
    # Cron jobs on GitHub can start late, so allow from 30 min before the set time.
    if not roundup_done and minutes >= hm(sched["roundup_time_new_york"]) - 30:
        return "roundup"
    if roundup_done and now_ny.hour in sched["update_hours_new_york"]:
        last = prev.get("updated_at")
        if last and (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(last)).total_seconds() < 40 * 60:
            print("Updated less than 40 minutes ago; skipping.")
            return None
        return "update"
    print(f"Not a scheduled time ({now_ny:%H:%M} New York); nothing to do.")
    return None


def fmt_clock(t, ar=False):
    h = t.hour % 12 or 12
    if ar:
        return f"{h}:{t.minute:02d} {'صباحاً' if t.hour < 12 else 'مساءً'}"
    return f"{h}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def build_prompt(cfg, prev, mode, now_ny, now_local, tz_name):
    with open(os.path.join(ROOT, "prompt", "rules.md"), encoding="utf-8") as f:
        rules = f.read()
    notes = cfg.get("watchlist_notes", {})
    wl = ", ".join(cfg["watchlist"])
    wl_notes = "\n".join(f"- {k}: {v}" for k, v in notes.items())
    ctx = [
        "## Right now",
        f"- New York time: {now_ny:%A %d %B %Y, %H:%M}",
        f"- Display time zone for every time you write: {tz_name} (now {now_local:%H:%M})",
        f"- Watchlist, in this order: {wl}",
    ]
    if wl_notes:
        ctx.append("- Watchlist notes:\n" + wl_notes)
    if mode == "roundup":
        ctx.append(
            "\n## Task\nThis is the full pre-market roundup, one hour before the US market opens. "
            "Search widely and write the whole brief from scratch. Start the 'latest' list fresh "
            "with today's overnight and pre-market news."
        )
    else:
        ctx.append(
            "\n## Task\nThis is an hourly update during the trading day. Below is the brief as it "
            "stands. Search for news since it was last updated. Update prices, movers, figures, the "
            "watchlist lines and stories where something changed, and re-rank if needed. Keep every "
            "earlier 'latest' item from today and add new ones on top with their times. Return the "
            "complete updated brief in the same JSON shape.\n\nCurrent brief:\n"
            + json.dumps({k: v for k, v in prev.items() if k in SHAPE_KEYS}, ensure_ascii=False)
        )
    return rules + "\n\n" + "\n".join(ctx)


SHAPE_KEYS = ["headline", "lede", "figures", "movers", "movers_note", "latest", "watchlist",
              "stories", "also_noted", "upcoming", "summary", "footer"]


def bi(o):
    if isinstance(o, str):
        return {"en": o, "ar": o}
    if not isinstance(o, dict):
        return {"en": "", "ar": ""}
    return {"en": str(o.get("en") or o.get("ar") or ""), "ar": str(o.get("ar") or o.get("en") or "")}


def clean_sources(lst):
    out = []
    for s in lst or []:
        if isinstance(s, dict) and s.get("name"):
            url = str(s.get("url") or "")
            out.append({"name": str(s["name"]), "url": url if url.startswith(("http://", "https://")) else ""})
    return out


def normalise(b, cfg):
    """Fill gaps so the page never breaks, and force the watchlist into your order."""
    n = {k: bi(b.get(k)) for k in ("headline", "lede", "movers_note", "summary", "footer")}
    n["figures"] = [
        {"label": bi(f.get("label")), "value": str(f.get("value", "")), "note": bi(f.get("note")), "positive": bool(f.get("positive"))}
        for f in b.get("figures") or [] if isinstance(f, dict)
    ][:6]
    mv = []
    for m in b.get("movers") or []:
        try:
            mv.append({"ticker": str(m["ticker"]), "pct": float(m["pct"])})
        except (KeyError, TypeError, ValueError):
            pass
    n["movers"] = sorted(mv, key=lambda m: -m["pct"])[:10]
    n["latest"] = [
        {"time": str(x.get("time", ""))[:5], "alert": bool(x.get("alert")), "text": bi(x.get("text")), "sources": clean_sources(x.get("sources"))}
        for x in b.get("latest") or [] if isinstance(x, dict)
    ]
    by = {str(w.get("ticker", "")).upper(): w for w in b.get("watchlist") or [] if isinstance(w, dict)}
    n["watchlist"] = []
    for t in cfg["watchlist"]:
        w = by.get(t)
        if w:
            n["watchlist"].append({"ticker": t, "text": bi(w.get("text")), "sources": clean_sources(w.get("sources"))})
        else:
            n["watchlist"].append({"ticker": t, "text": {"en": "No update in this run.", "ar": "لا يوجد تحديث في هذه الدورة."}, "sources": []})
    n["stories"] = [
        {"title": bi(s.get("title")), "body": bi(s.get("body")), "why": bi(s.get("why")),
         "label": s.get("label") if s.get("label") in ("single-source", "unconfirmed") else "confirmed",
         "sources": clean_sources(s.get("sources"))}
        for s in b.get("stories") or [] if isinstance(s, dict)
    ]
    n["also_noted"] = [
        {"title": bi(s.get("title")), "body": bi(s.get("body")), "sources": clean_sources(s.get("sources"))}
        for s in b.get("also_noted") or [] if isinstance(s, dict)
    ]
    n["upcoming"] = [{"when": bi(c.get("when")), "what": bi(c.get("what"))} for c in b.get("upcoming") or [] if isinstance(c, dict)]
    return n


def merge_latest(new, prev_latest):
    """Keep earlier items the AI dropped, so 'Latest' only grows during the day."""
    seen_times = {x["time"] for x in new}
    kept = [x for x in prev_latest or [] if x.get("time") not in seen_times]
    return new + kept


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

    cfg = load_json(os.path.join(ROOT, "config.json"))
    brief_path = os.path.join(ROOT, "site", "brief.json")
    prev = load_json(brief_path, {}) or {}

    now_utc = dt.datetime.now(dt.timezone.utc)
    now_ny = now_utc.astimezone(NY)
    tz_name = cfg.get("display_timezone", "Asia/Riyadh")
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

    prompt = build_prompt(cfg, prev, mode, now_ny, now_local, tz_name)
    raw = ask(provider, prompt, model, api_key, web=True, max_searches=cfg.get("max_web_searches_per_run", 25))
    try:
        data = extract_json(raw)
    except Exception as e:
        print(f"Reply was not clean JSON ({e}); asking the AI to fix its format.")
        fix = ("Turn the following text into ONE valid JSON object with exactly these keys: "
               + ", ".join(SHAPE_KEYS) + ". Keep all facts and links as they are. Reply with JSON only.\n\n" + raw)
        data = extract_json(ask(provider, fix, model, api_key, web=False))

    brief = normalise(data, cfg)
    if mode == "update":
        brief["latest"] = merge_latest(brief["latest"], prev.get("latest"))

    city_en, city_ar = CITY.get(tz_name, (tz_name.split("/")[-1].replace("_", " "), tz_name))
    d = now_local
    brief.update({
        "title": cfg.get("title"),
        "date_line": {
            "en": f"{d:%A} {d.day} {d:%B %Y} · This page updates through the day as important news lands; all times are {city_en} time",
            "ar": f"{AR_DAYS[d.weekday()]} {d.day} {AR_MONTHS[d.month - 1]} {d.year} · تُحدَّث هذه الصفحة على مدار اليوم عند وصول أخبار مهمة، وجميع الأوقات بتوقيت {city_ar}",
        },
        "last_updated": {
            "en": f"Last updated {fmt_clock(d)} {city_en}",
            "ar": f"آخر تحديث {fmt_clock(d, True)} بتوقيت {city_ar}",
        },
        "made_by": f"{provider} / {model}",
        "trusted_sources": cfg.get("trusted_sources", []),
        "roundup_date": now_ny.date().isoformat() if mode == "roundup" else prev.get("roundup_date"),
        "updated_at": now_utc.isoformat(timespec="seconds"),
        "mode": mode,
        "watchlist_source": wl_source,
    })

    os.makedirs(os.path.dirname(brief_path), exist_ok=True)
    with open(brief_path, "w", encoding="utf-8") as f:
        json.dump(brief, f, ensure_ascii=False, indent=1)
    print("wrote", render(brief))

    # Phone notifications (optional): roundup summary, and alerts in US trading hours only.
    if mode == "roundup":
        telegram("Pre-market brief\n" + brief["summary"]["en"])
    lo, hi = (hm(x) for x in cfg["schedule"]["alerts_only_between_new_york"])
    if lo <= now_ny.hour * 60 + now_ny.minute <= hi:
        old = {(x.get("time"), x.get("text", {}).get("en")) for x in prev.get("latest") or []}
        for x in brief["latest"]:
            if x["alert"] and (x["time"], x["text"]["en"]) not in old:
                link = next((s["url"] for s in x["sources"] if s["url"]), "")
                telegram(f"Alert {x['time']}: {x['text']['en']}\n{link}")


if __name__ == "__main__":
    main()
