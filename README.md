# News Brief

A daily market news brief in English and Arabic, written by the AI of your choice from free news sources. It updates every 10 minutes during US trading hours. The free Gemini tier is enough.

**What you get:** one web page with a headline summary, your watchlist, key market numbers, the top stories with "why it matters", every news item scored 1–10 with a filter, upcoming events, and sources. It has an English/Arabic switch, light and dark themes, and sections you can fold away.

## Make your own copy (about 15 minutes, free)

1. **Copy this repository.** Click **Use this template → Create a new repository**. Choose **Public**, which gives you unlimited free automation minutes; your key stays secret anyway.
2. **Get a free AI key** at [aistudio.google.com/apikey](https://aistudio.google.com/apikey). It starts with `AIza`. Claude (`sk-ant-…`) and ChatGPT (`sk-…`) keys work too, but they are paid.
3. **Save the key in your copy:** **Settings → Secrets and variables → Actions → New repository secret**. For Name, type `AI_API_KEY`. For Secret, paste the key.
4. **Turn on the timer:** open the **Actions** tab and enable workflows. Then click **News brief → Run workflow**.
5. **Put the page online:** connect your copy to Cloudflare Pages or Workers (free) and set the output folder to `site`. See `SETUP-GUIDE.md`, step 6.
6. **Make it yours:** open your page and click **Settings**. There you can pick your watchlist (or paste a TradingView share link), your sectors and your news sources. Copy the result into `config.json`.

Full plain-language instructions are in **SETUP-GUIDE.md**.

## How it works

- `app/collect.py` reads free RSS feeds and Yahoo Finance prices. No AI is involved in this step.
- If there are new headlines, **one** AI request ranks, scores, summarizes and translates them.
  - The AI never searches the web.
  - Every link comes from the feeds, so the AI can't make up a source.
  - The numbers come from price data, not from the AI.
- The page is rebuilt in `site/` and committed. Your host publishes it.

Your API key lives only in GitHub Secrets. It is never written into any file or page.

*Not investment advice. "Why it matters" lines are AI analysis.*
