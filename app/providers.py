"""Talk to whichever AI provider the API key belongs to.

Each provider gets the same prompt and must return the same JSON. The rest
of the app never needs to know which AI wrote the brief.

Supported:
  anthropic  (Claude)   key starts with "sk-ant-"   web search: yes
  openai     (ChatGPT)  key starts with "sk-"       web search: yes
  gemini     (Google)   key starts with "AIza"      web search: yes (Google Search grounding)
  mock       (testing)  no key needed               returns the sample brief, no internet
"""

import json
import os
import time

# Default model per provider when AI_MODEL is left empty.
# The Claude model is checked. The OpenAI and Gemini names are educated
# guesses (Dec 2026); set AI_MODEL to the newest model you see in your
# provider's dashboard if these are out of date.
DEFAULT_MODELS = {
    "anthropic": "claude-opus-5-5",
    "openai": "gpt-5",
    "gemini": "gemini-2.5-pro",
    "mock": "sample-data",
}


def detect_provider(api_key: str, override: str = "") -> str:
    override = (override or "").strip().lower()
    aliases = {"claude": "anthropic", "chatgpt": "openai", "gpt": "openai", "google": "gemini"}
    override = aliases.get(override, override)
    if override:
        if override not in DEFAULT_MODELS:
            raise SystemExit(f"AI_PROVIDER '{override}' is not supported. Use anthropic, openai or gemini.")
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
    raise SystemExit("Could not tell which AI this key belongs to. Set the AI_PROVIDER variable to anthropic, openai or gemini.")


def _retry(fn, attempts=3):
    for i in range(attempts):
        try:
            return fn()
        except Exception as e:  # network blips, rate limits, overloaded servers
            if i == attempts - 1:
                raise
            wait = 20 * (i + 1)
            print(f"  call failed ({type(e).__name__}: {str(e)[:200]}); retrying in {wait}s")
            time.sleep(wait)


# ---------------------------------------------------------------- Anthropic
def _anthropic(prompt, model, api_key, web, max_searches):
    import anthropic

    client = anthropic.Anthropic(api_key=api_key, max_retries=3, timeout=900)
    tools = [{"type": "web_search_20260209", "name": "web_search", "max_uses": max_searches}] if web else []
    messages = [{"role": "user", "content": prompt}]

    def call(msgs, use_fallbacks):
        kwargs = dict(
            model=model,
            max_tokens=64000,
            messages=msgs,
            output_config={"effort": "medium"},
        )
        if tools:
            kwargs["tools"] = tools
        if use_fallbacks:
            # If Claude's safety filter declines, the API retries on another
            # Claude model in the same call instead of failing the run.
            with client.beta.messages.stream(
                betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs
            ) as s:
                return s.get_final_message()
        with client.messages.stream(**kwargs) as s:
            return s.get_final_message()

    use_fb = True
    for _ in range(6):  # web search turns can pause; resume up to 5 times
        try:
            resp = call(messages, use_fb)
        except anthropic.BadRequestError as e:
            if use_fb and "fallback" in str(e).lower():
                use_fb = False  # model or account doesn't support fallbacks; carry on without
                resp = call(messages, False)
            else:
                raise
        if resp.stop_reason == "pause_turn":
            messages = [messages[0], {"role": "assistant", "content": resp.content}]
            continue
        break
    if resp.stop_reason == "refusal":
        raise RuntimeError("Claude declined this request (refusal). Try again later or another model.")
    return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")


# ------------------------------------------------------------------- OpenAI
def _openai(prompt, model, api_key, web, max_searches):
    from openai import OpenAI

    client = OpenAI(api_key=api_key, timeout=900, max_retries=3)
    kwargs = dict(model=model, input=prompt)
    if web:
        kwargs["tools"] = [{"type": "web_search"}]
    resp = client.responses.create(**kwargs)
    return resp.output_text


# ------------------------------------------------------------------- Gemini
def _gemini(prompt, model, api_key, web, max_searches):
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    config = types.GenerateContentConfig(
        tools=[types.Tool(google_search=types.GoogleSearch())] if web else None,
        max_output_tokens=65536,
    )
    resp = client.models.generate_content(model=model, contents=prompt, config=config)
    return resp.text or ""


# --------------------------------------------------------------------- Mock
def _mock(prompt, model, api_key, web, max_searches):
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "..", "sample", "brief.sample.json"), encoding="utf-8") as f:
        return f.read()


CALLERS = {"anthropic": _anthropic, "openai": _openai, "gemini": _gemini, "mock": _mock}


def ask(provider, prompt, model, api_key, web=True, max_searches=25):
    """Send the prompt, return the raw text the AI wrote."""
    return _retry(lambda: CALLERS[provider](prompt, model, api_key, web, max_searches))


def extract_json(text: str) -> dict:
    """Pull the JSON object out of the AI's reply, tolerating stray text or ``` fences."""
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[-1].rsplit("```", 1)[0]
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in reply")
    return json.loads(t[start : end + 1])
