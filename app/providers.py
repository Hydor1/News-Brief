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

    def rank(n):
        m = re.search(r"(\d+(?:\.\d+)?)", n)
        ver = float(m.group(1)) if m else 0.0
        return ("latest" not in n, "preview" in n or "exp" in n, "lite" in n, -ver)

    ordered = [wanted] + [n for n in sorted(set(names), key=rank) if n != wanted]
    return ordered[:5]


def _gemini(prompt, model, api_key):
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    config = types.GenerateContentConfig(response_mime_type="application/json", max_output_tokens=60000, temperature=0.3)
    last = None
    for name in _gemini_candidates(client, model):
        for attempt in range(2):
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
                    if attempt == 0 and secs <= 90 and "PerDay" not in msg:
                        print(f"  rate limit; waiting {secs:.0f}s")
                        time.sleep(secs + 2)
                        continue
                    print("  this model's free quota is used up; trying another model")
                elif "404" in msg or "NOT_FOUND" in msg:
                    print(f"  model {name} not available to this key; trying another")
                else:
                    print(f"  error: {msg[:200]}")
                    if attempt == 0:
                        time.sleep(15)
                        continue
                break
    raise RuntimeError(f"No Gemini model worked. Last error: {str(last)[:400]}")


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
