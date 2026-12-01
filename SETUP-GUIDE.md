# Your own news brief: setup guide

This is your own copy of the daily news brief. It has the same page, the same sections in the same order, and the same English/Arabic button. The difference is that **you choose which AI writes it**. Paste a Claude, ChatGPT or Gemini key and that AI does the work. Nothing else changes.

You don't need to know how to code. Setup takes about 30 minutes, and you only do it once.

---

## How it works

1. **GitHub** (free) stores the files and runs the job on a timer. On US trading days it runs once an hour from 8:30 AM to 4:30 PM New York time (4:30 PM to 12:30 AM Riyadh in winter).
2. At **8:30 AM New York**, one hour before the market opens, the AI writes the full roundup. At every hour after that it updates the page and adds new items to "Latest". On weekends and US market holidays it doesn't run.
3. The AI searches the web, follows the rulebook in `prompt/rules.md`, and sends back the news in a fixed format. The app turns that into the page.
4. **Cloudflare Pages** (free) puts the page online at your own link. Cloudflare Access (also free) makes sure only you can open it.

**Your API key never appears on the page.** It is stored in GitHub's locked "Secrets" area. Only the timed job can read it, and even you can't view it again after saving it.

---

## What it costs

- GitHub, Cloudflare Pages and Cloudflare Access are free at this size.
- **The AI is not free.** You pay your AI provider for each run. This is a rough estimate that I have not measured, and real costs depend on how much news there is:
  - Claude Opus 5.5 (the default): about $0.50 to $1.50 per run, so roughly **$100 to $300 a month** with 9 runs per trading day.
  - Claude Sonnet 5.5, or a mid-size ChatGPT or Gemini model: roughly half that.
- To spend less, use a cheaper model (step 4) or run fewer hours (see "Changing things later").
- Set a monthly spending limit in your provider's billing page. All three providers offer one.

---

## Step 1: Get an API key

You only need one key, from the AI you want to use:

| AI | Where to get the key | What the key starts with |
|---|---|---|
| Claude (Anthropic) | console.anthropic.com → API Keys | `sk-ant-` |
| ChatGPT (OpenAI) | platform.openai.com → API keys | `sk-` |
| Gemini (Google) | aistudio.google.com → Get API key | `AIza` |

Each provider asks you to add a payment card before the key works. Copy the key somewhere safe for a few minutes, because you'll paste it in step 3.

## Step 2: Put the files on GitHub

1. Make a free account at **github.com**.
2. Click **+** (top right) → **New repository**. Name it `news-brief` and choose **Private**. Click **Create repository**.
3. On the new page, click **uploading an existing file**.
4. Unzip `news-brief-app.zip` on your computer. Drag **everything inside the folder** onto the GitHub page, including the hidden `.github` folder.
   - On a Mac, press Cmd+Shift+. in Finder to see hidden folders.
   - On Windows, go to View → Show → Hidden items.
5. Click **Commit changes**.

Check: the repository should show the folders `.github`, `app`, `prompt`, `sample`, `site` and `template`. If `.github` is missing, the timer won't run.

## Step 3: Save your key in GitHub

1. In your repository, go to **Settings** → **Secrets and variables** → **Actions**.
2. On the **Secrets** tab, click **New repository secret**.
3. For Name, type exactly `AI_API_KEY`. For Secret, paste your key. Click **Add secret**.

That's all it needs. The app works out which AI the key belongs to from how the key starts.

## Step 4 (optional): Choose a model

The app picks a sensible model for each AI. To choose one yourself:

1. Stay on the same page and open the **Variables** tab. Click **New repository variable**.
2. For Name, type `AI_MODEL`. For Value, type the model name, for example:
   - Claude: `claude-opus-5-5` (default) or `claude-sonnet-5-5` (cheaper)
   - ChatGPT: `gpt-5` (default)
   - Gemini: `gemini-2.5-pro` (default)

The ChatGPT and Gemini defaults are my best guess at what's current. If your provider's dashboard shows a newer model, put its name here.

If the app ever guesses the wrong AI from your key, add a variable named `AI_PROVIDER` with the value `anthropic`, `openai` or `gemini`.

## Step 5: Test it

1. Open the **Actions** tab. If GitHub asks, click **I understand my workflows, go ahead and enable them**.
2. Click **News brief** on the left, then **Run workflow** → keep **roundup** selected → **Run workflow**.
3. Wait 3 to 10 minutes. A green tick means it worked. A red cross means something failed: click it to read the error. The most common cause is a key without credit.
4. Once it succeeds, the `site` folder holds your new page (`index.html`).

## Step 6: Put the page online, privately

1. Make a free account at **dash.cloudflare.com**.
2. Go to **Workers & Pages** → **Create** → **Pages** → **Connect to Git**. Sign in to GitHub and choose your `news-brief` repository.
3. Use these build settings:
   - Framework preset: **None**
   - Build command: *(leave empty)*
   - Build output directory: `site`
4. Click **Save and Deploy**. You'll get a link like `news-brief-xxx.pages.dev`.
5. Make it private. In Cloudflare, go to **Zero Trust** → **Access** → **Applications** → **Add an application** → **Self-hosted**. Enter your `pages.dev` address, and add a policy that allows only your email address. Now when you open the link, Cloudflare emails you a one-time code first.

From now on, every hourly run updates the page by itself.

---

## Changing things later

| To change… | Do this |
|---|---|
| **Which AI writes the brief** | Settings → Secrets and variables → Actions → `AI_API_KEY` → **Update**, and paste the new key. If you had set `AI_MODEL`, change or delete it too. |
| The model | Change the `AI_MODEL` variable. |
| Watchlist | Best: link your TradingView list (see "Keep your watchlist in sync" below). Otherwise edit the `watchlist` list in `config.json`. |
| Update hours | `config.json` → `update_hours_new_york`. For example, `[10, 12, 14, 16]` gives 4 updates a day instead of 8. |
| The rules the AI follows | Edit `prompt/rules.md` in plain English. Leave the "Output" part as it is. |
| Trusted sources table | `config.json` → `trusted_sources`. |

The bottom of the page shows which AI and model wrote it, for example "Written by: anthropic / claude-opus-5-5". That way you can compare the AIs.

## Keep your watchlist in sync

The brief can read your watchlist from TradingView or Yahoo Finance, so you don't have to type it twice. It checks the list at the start of every run. A change you make is picked up within the hour.

### TradingView (recommended: updates by itself)
1. In TradingView, open the watchlist panel and choose the list you want.
2. Open the list menu (the list's name at the top) and turn on **Share list**. Copy the link.
3. In GitHub, go to Settings → Secrets and variables → Actions → **Variables** tab → **New repository variable**. For Name, type `WATCHLIST_URL`. For Value, paste the link.

After that, any stock you add or remove in TradingView shows up in the brief on the next run, in the same order as your list. Section headers in your list are ignored.

**Limits:**
- Anyone who has the link can see your list, so it's not a secret.
- If you turn sharing off, the brief keeps using the last list it read.
- TradingView has no official way for apps to read lists. The app reads the shared page the way a browser does, and I could not test it against a real shared page from here. If TradingView changes that page, the sync can stop working. If that happens, the brief keeps your last list and prints a warning in the run log on the Actions tab.

### Yahoo Finance (manual: one upload when you change the list)
Yahoo doesn't offer a share link for watchlists. The only official way to get a list out is to download it as a file.
1. On a computer, open Yahoo Finance → **My Portfolio** → your watchlist → **⋯** (more options) → **Download**.
2. In your GitHub repository, click **Add file** → **Upload files**. Upload the downloaded file renamed to `watchlist.csv` → **Commit changes**.

Repeat this whenever you change the list in Yahoo. If both are set up, the TradingView link wins.

Crypto symbols are cleaned up so they match the brief. For example, `BITSTAMP:BTCUSD` on TradingView and `BTC-USD` on Yahoo both become `BTCUSD`. The note under the watchlist on the page says where the list came from.

## Themes

Next to the language button there is a theme menu. "Main" is the current design: white and vermilion by day, dark brown at night, following your phone's or computer's setting. You can also pick:
- **Light:** Classic, Sand, Ice
- **Dark:** Night, Graphite, Midnight

Your choice is remembered on each device.

## Optional: alerts on your phone (Telegram)

Without this, the page updates silently. With it, you get the 3-line roundup summary each morning, plus a message for important news during US trading hours only.

1. In Telegram, message **@BotFather** and send `/newbot`. Follow the steps and copy the **token** it gives you.
2. Send any message to your new bot. Then open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser, replacing `<TOKEN>` with your token, and copy the number after `"chat":{"id":`.
3. Add two GitHub secrets the same way as in step 3: `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.

---

## Good to know

- **GitHub's timer can run 5 to 30 minutes late** when GitHub is busy. The app allows for this.
- **The holiday list** in `app/generate.py` covers 2026 and 2027. Check it once a year.
- **If a run fails**, the old page stays up, and GitHub emails you about the failure.
- **The quality depends on the AI you pick.** All three follow the same rules, but they search the web differently. Claude and ChatGPT use their own web search tools. Gemini uses Google Search.
- **Nothing here is investment advice.** "Why it matters" lines are the AI's analysis.

## What's in the folder

```
.github/workflows/brief.yml   the hourly timer
app/generate.py               decides roundup or update, calls the AI, saves the result
app/providers.py              talks to Claude, ChatGPT or Gemini
app/render.py                 turns the result into the page
app/watchlist.py              reads your TradingView link or Yahoo watchlist.csv
template/page.html            the page design (same as your current brief)
prompt/rules.md               the rulebook the AI follows
config.json                   watchlist, hours and sources
site/                         the finished page (updated automatically)
sample/brief.sample.json      sample data, used for testing without a key
```

To try it on your own computer without a key: `AI_PROVIDER=mock python app/generate.py --mode roundup`
