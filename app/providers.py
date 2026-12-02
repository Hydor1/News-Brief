"""Talk to whichever AI provider the API key belongs to.

The AI no longer searches the web. The app collects the news itself (see
collect.py) and the AI only ranks, summarizes and translates it. That keeps
each run to one small request, which fits Gemini's free tier.

Supported:
  gemini     (Google)   key starts with "AIza"      free tier works
  anthropic  (Claude)   key starts with "sk-ant-"   paid
  openai     (ChatGPT)  key starts with "sk-"       paid
  mock       (testing)  no key needed, returns sample data
"""

import json
import os
import re
import time

# Default model per provider when AI_MODEL is empty. For Gemini the app also
# looks up which Flash models your key can use and tries them in turn, so an
# old or renamed model name doesn't break the run.
DEFAULT_MODELS = {
    "gemini": "gemini-flash-latest",
    "anthropic": "claude-opus-5-5",
    "openai": "gpt-5",
    "mock": "sample-data",
}


def detect_provider(api_key: str, override: str = "") -> str:
    override = (override or "").strip().lower()
    aliases = {"claude": "anthropic", "chatgpt": "openai", "gpt": "openai", "google": "gemini"}
    override = aliases.get(override, override)
    if override:
        if override not in DEFAULT_MODELS:
            raise SystemExit(f"AI_PROVIDER '{override}' is not supported. Use gemini, anthropic or openai.")
        return override
    key = (api_key or "").strip()
    if not key:
        raise SystemExit("No AI_API_KEY secret found. Add it in GitHub: Settings > Secrets and variables > Actions.")
    if key.startswith("sk-ant-"):
        return "anthropic"
    if key.startswith("AIza"):
        return "gemini"
    if key.startswith("sk-"):
        return "openai"
    raise SystemExit("Could not tell which AI this key belongs to. Set the AI_PROVIDER variable to gemini, anthropic or openai.")


# ------------------------------------------------------------------- Gemini
_SKIP = ("image", "tts", "audio", "live", "embedding", "vision", "robotics", "computer", "native")


def _gemini_candidates(client, wanted):
    """The model you asked for first, then other text Flash models your key can use, newest first."""
    names = []
    try:
        for m in client.models.list():
            name = (m.name or "").replace("models/", "")
            actions = getattr(m, "supported_actions", None) or []
            if "generateContent" not in actions or "flash" not in name or any(s in name for s in _SKIP):
                continue
            names.append(name)
    except Exception as e:
        print(f"  could not list Gemini models ({str(e)[:120]})")

    def ver(n):
        m = re.search(r"(\d+(?:\.\d+)?)", n)
        return float(m.group(1)) if m else 0.0

    names = sorted(set(names), key=ver, reverse=True)
    prev = [n for n in names if "preview" in n or "exp" in n]
    lite = [n for n in names if "lite" in n and n not in prev]
    full = [n for n in names if n not in lite and n not in prev]
    # Mix full Flash and Flash-Lite: when one family is overloaded, the other often still answers.
    mixed = []
    for i in range(max(len(full), len(lite))):
        mixed += full[i:i + 1] + lite[i:i + 1]
    ordered = [wanted] + [n for n in mixed + prev if n != wanted]
    return ordered[:8]


def _gemini(prompt, model, api_key):
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    config = types.GenerateContentConfig(response_mime_type="application/json", max_output_tokens=60000, temperature=0.3)
    candidates = _gemini_candidates(client, model)
    gone = set()  # models that don't exist for this key or have no quota left today
    last = None
    # Up to three rounds. Between rounds, wait longer: "high demand" errors usually pass in a few minutes.
    for rnd, pause in enumerate((0, 60, 150)):
        live = [n for n in candidates if n not in gone]
        if not live:
            break
        if pause:
            print(f"  all Gemini models busy; waiting {pause}s before trying again (round {rnd + 1} of 3)")
            time.sleep(pause)
        for name in live[: (8 if rnd < 2 else 3)]:
            try:
                print(f"  asking Gemini model {name}")
                resp = client.models.generate_content(model=name, contents=prompt, config=config)
                if not resp.text:
                    raise RuntimeError("empty reply")
                return resp.text, name
            except Exception as e:
                last, msg = e, str(e)
                if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                    wait = re.search(r"retry in ([\d.]+)s|retryDelay['\"]?:\s*['\"]?(\d+)", msg)
                    secs = float(next(g for g in wait.groups() if g)) if wait else 60
                    if "PerDay" in msg or secs > 90:
                        print(f"  {name}: free quota used up for today; skipping it")
                        gone.add(name)
                    else:
                        print(f"  {name}: per-minute limit; waiting {secs:.0f}s")
                        time.sleep(secs + 2)
                elif "404" in msg or "NOT_FOUND" in msg:
                    print(f"  {name}: not available to this key")
                    gone.add(name)
                elif any(k in msg for k in ("503", "UNAVAILABLE", "overloaded", "500", "INTERNAL", "high demand")):
                    print(f"  {name}: busy right now (Google says high demand)")
                    time.sleep(8)
                else:
                    print(f"  {name}: error {msg[:200]}")
                    time.sleep(8)
    raise RuntimeError(f"No Gemini model worked. Last error: {str(last)[:300]}")


# ---------------------------------------------------------------- Anthropic
def _anthropic(prompt, model, api_key):
    import anthropic

    client = anthropic.Anthropic(api_key=api_key, max_retries=3, timeout=900)
    with client.messages.stream(model=model, max_tokens=64000, messages=[{"role": "user", "content": prompt}],
                                output_config={"effort": "medium"}) as s:
        resp = s.get_final_message()
    if resp.stop_reason == "refusal":
        raise RuntimeError("Claude declined this request (refusal).")
    return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text"), model


# ------------------------------------------------------------------- OpenAI
def _openai(prompt, model, api_key):
    from openai import OpenAI

    client = OpenAI(api_key=api_key, timeout=900, max_retries=3)
    return client.responses.create(model=model, input=prompt).output_text, model


# --------------------------------------------------------------------- Mock
def _mock(prompt, model, api_key):
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "..", "sample", "brief.sample.json"), encoding="utf-8") as f:
        return f.read(), model


CALLERS = {"gemini": _gemini, "anthropic": _anthropic, "openai": _openai, "mock": _mock}


def ask(provider, prompt, model, api_key):
    """Send the prompt. Returns (raw text, model actually used)."""
    return CALLERS[provider](prompt, model, api_key)


def extract_json(text: str) -> dict:
    """Pull the JSON object out of the AI's reply, tolerating stray text or ``` fences."""
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[-1].rsplit("```", 1)[0]
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in reply")
    return json.loads(t[start : end + 1])
