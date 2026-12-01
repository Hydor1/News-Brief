"""Turn brief.json into the finished web page (site/index.html).

Run on its own to rebuild the page without calling any AI:
    python app/render.py
"""

import json
import os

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
    return path


if __name__ == "__main__":
    with open(os.path.join(ROOT, "site", "brief.json"), encoding="utf-8") as f:
        print("wrote", render(json.load(f)))
