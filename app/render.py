"""Turn brief.json into the finished web page (site/index.html).

Run on its own to rebuild the page without calling any AI:
    python app/render.py
"""

import json
import os
import shutil

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def render(brief: dict, out_dir: str = None) -> str:
    out_dir = out_dir or os.path.join(ROOT, "site")
    with open(os.path.join(ROOT, "template", "page.html"), encoding="utf-8") as f:
        page = f.read()
    data = json.dumps(brief, ensure_ascii=False)
    # Make the JSON safe to sit inside a <script> tag.
    data = data.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    page = page.replace("__BRIEF_JSON__", data)
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "index.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
    # The Settings and welcome pages have no data in them; copy them next to the brief.
    for name in ("settings.html", "welcome.html"):
        src = os.path.join(ROOT, "template", name)
        if os.path.exists(src):
            shutil.copyfile(src, os.path.join(out_dir, name))
    # The starter config.json is published so the Settings page works even
    # without the Cloudflare sign-in. Your own saved settings (BRIEF_CONFIG)
    # are never written into the site: the Settings page reads them through
    # the signed-in Worker instead.
    cfg_src, cfg_out = os.path.join(ROOT, "config.json"), os.path.join(out_dir, "config.json")
    if os.environ.get("BRIEF_CONFIG", "").strip():
        if os.path.exists(cfg_out):
            os.remove(cfg_out)
    elif os.path.exists(cfg_src):
        shutil.copyfile(cfg_src, cfg_out)
    return path


if __name__ == "__main__":
    with open(os.path.join(ROOT, "site", "brief.json"), encoding="utf-8") as f:
        print("wrote", render(json.load(f)))
