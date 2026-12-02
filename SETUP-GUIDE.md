# Your own news brief: setup guide

This is your own copy of the daily news brief. It has the same page, the same sections in the same order, and the same English/Arabic button. The difference is that **you choose which AI writes it**. Paste a Gemini, Claude or ChatGPT key and that AI does the work. Nothing else changes.

**It can run completely free.** The app collects the news itself from free public news feeds. The AI only ranks, summarizes and translates what was collected, so a free Gemini key is enough.

You don't need to know how to code. Setup takes about 30 minutes, and you only do it once.

---

## How it works

1. **GitHub** (free) stores the files and runs the job on a timer, Monday to Friday.
2. At **8:30 AM New York** (one hour before the market opens), the AI writes the full roundup. After that:
   - **During US trading hours (9:30 AM to 4:00 PM New York):** the app checks the news feeds **every 10 minutes**.
   - **The rest of the day:** it checks **once an hour**.
   - **The AI is only asked when there are new headlines.** If nothing new came in, the page stays as it is and no free quota is used.
   - **US market holidays:** it doesn't run.
   - **Public repository:** GitHub Actions minutes are free and unlimited, so the 10-minute checks cost nothing. A private repository has a monthly limit, and the 10-minute checks would use it up. Set the check to 60 minutes in Settings if you keep it private.
3. Each run, the app first reads free news feeds and prices (see "Where the news comes from"). It then sends one short request to the AI. The AI picks the most important stories, writes the summaries and the Arabic translation, and follows the rulebook in `prompt/rules.md`. The AI does not search the web, so it can't make up sources: every link on the page comes straight from the feeds.
4. **A free Cloudflare Worker** puts the page online at your own link, with a password so only you see your brief.

**Your API key never appears on the page.** It is stored in GitHub's locked "Secrets" area. Only the timed job can read it, and even you can't view it again after saving it.

---

## What it costs

- GitHub and Cloudflare Workers are free at this size.
- **Gemini's free tier is enough.** The AI is only asked when there are new headlines, with a safety ceiling of 60 requests a day (you can change it in Settings). A busy day is typically 30 to 55 requests, within Google's free daily limit as I read it today; Google can change its limits. If one Gemini model's free quota runs out, the app automatically tries another free Flash model.
- Claude and ChatGPT keys also work, but they are paid. Because the AI no longer searches the web, they cost much less than before: roughly a few dollars a month on a mid-size model (a rough estimate I have not measured).

---

## Step 1: Get an API key

You only need one key, from the AI you want to use:

| AI | Where to get the key | What the key starts with |
|---|---|---|
| **Gemini (Google), free** | aistudio.google.com → Get API key | `AIza` |
| Claude (Anthropic), paid | console.anthropic.com → API Keys | `sk-ant-` |
| ChatGPT (OpenAI), paid | platform.openai.com → API keys | `sk-` |

Gemini's free key needs no payment card. Claude and ChatGPT ask for one. Copy the key somewhere safe for a few minutes, because you'll paste it in step 3.

## Step 2: Put the files on GitHub

1. Make a free account at **github.com**.
2. Click **+** (top right) → **New repository**. Name it `news-brief`.
   - Choose **Public** (recommended). Public repositories get unlimited free GitHub Actions minutes. Your API key stays secret either way.
   - Click **Create repository**.

   If someone has shared their copy as a template, it's even easier: open their repository, click **Use this template → Create a new repository**, and skip to step 3.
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

**For Gemini, the best choice is to leave this empty.** The app then looks up which free Flash models your key can use and picks one that works. If a model is renamed, retired or out of free quota, it moves on to the next one. To choose a model yourself anyway:

1. Stay on the same page and open the **Variables** tab. Click **New repository variable**.
2. For Name, type `AI_MODEL`. For Value, type the model name, for example:
   - Gemini: a Flash model name from aistudio.google.com. Pro models are usually not free.
   - Claude: `claude-opus-5-5` (default) or `claude-sonnet-5-5` (cheaper)
   - ChatGPT: `gpt-5` (default; my best guess at the current name)

If the app ever guesses the wrong AI from your key, add a variable named `AI_PROVIDER` with the value `anthropic`, `openai` or `gemini`.

## Step 5: Test it

1. Open the **Actions** tab. If GitHub asks, click **I understand my workflows, go ahead and enable them**.
2. Click **News brief** on the left, then **Run workflow** → keep **roundup** selected → **Run workflow**.
3. Wait 3 to 10 minutes. A green tick means it worked. A red cross means something failed: click it to read the error. The most common cause is a key without credit.
4. Once it succeeds, the `site` folder holds your new page (`index.html`).

## Step 6: Put the page online (Cloudflare, free)

1. Make a free account at **dash.cloudflare.com**.
2. Go to **Workers & Pages** → **Create** → **Workers** → **Import a repository** (it may say **Connect to Git**). Sign in to GitHub and choose your repository.
3. When it asks for the commands:
   - Build command: *(leave empty)*
   - Deploy command: `npx wrangler deploy`
4. Click **Deploy**. You get a link like `news-brief.yourname.workers.dev`. Every time the brief updates, Cloudflare publishes the new page by itself.

## Step 7: Password and Save button

This step does two things. Only you (after typing a password) see your brief and Settings. Visitors see a short page that shows them how to make their own copy. And the **Save** button on the Settings page starts working, so changes apply by themselves in a few minutes.

### 7a. Make a GitHub token (lets the Save button store your settings)
1. On github.com, click your profile photo (top right) → **Settings**.
2. At the bottom of the left menu, click **Developer settings** → **Personal access tokens** → **Fine-grained tokens** → **Generate new token**.
3. Fill in:
   - **Token name:** `news-brief-save`
   - **Expiration:** the longest offered (for example 1 year). Put a reminder in your calendar to make a new one before then.
   - **Repository access:** **Only select repositories** → pick your brief repository.
4. Under **Permissions** → **Repository permissions**, set:
   - **Actions:** Read and write
   - **Variables:** Read and write
   - **Contents:** Read-only
   - (Metadata turns on by itself as Read-only. Leave everything else as "No access".)
5. Click **Generate token**, then copy it. It starts with `github_pat_`. GitHub shows it only once, so paste it somewhere safe for the next step.

### 7b. Add three secrets in Cloudflare
1. In Cloudflare, open **Workers & Pages** → your worker → **Settings** → **Variables and Secrets** → **Add**.
2. Add these three, each with **Type: Secret**:

| Variable name | Value |
|---|---|
| `ADMIN_PASSWORD` | a password you choose (long is better) |
| `GITHUB_TOKEN` | the token from 7a |
| `GITHUB_REPO` | your repository, like `yourname/News-Brief` |

3. Click **Deploy** (or **Save**) after adding them.

### 7c. Sign in
1. Open your page. You now see the welcome page that visitors see.
2. Click **Owner sign-in** and type your password. Your browser remembers you for 60 days on that device. To sign out, open Settings → **Sign out**.

If you skip step 7, the page stays public and the Settings page shows copy-and-paste steps instead of the Save button.

---

## Changing things later

| To change… | Do this |
|---|---|
| **Which AI writes the brief** | Settings → Secrets and variables → Actions → `AI_API_KEY` → **Update**, and paste the new key. If you had set `AI_MODEL`, change or delete it too. |
| The model | Change the `AI_MODEL` variable. |
| Watchlist, sectors, news sources, title, time zone, how often it checks | The **Settings** button on your brief page, then **Save** (see "The Settings page" below). |
| The rules the AI follows | Edit `prompt/rules.md` in plain English. Leave the "Output" part as it is. |
| Descriptions in the sources table | `trusted_sources` in your settings (download them from the Settings page, edit, load and Save). |

The bottom of the page shows which AI and model wrote it, for example "Written by: anthropic / claude-opus-5-5". That way you can compare the AIs.

## The Settings page

Your brief page has a **Settings** button next to the language and theme buttons. It opens a form where you can:
- **Watchlist:** paste your TradingView share link, or type your stocks.
- **Sectors:** tick or untick the sectors you follow, or add a new one (for example "Biotech"). Turning a sector off also turns off its news sources.
- **News sources:** tick or untick sources, or add any news website. Paste its RSS link, or simply its address (like `theverge.com`): the app finds the site's feed itself, and if there is none, reads that site's headlines through Google News. For the category, pick one from the list or type a new one, and a new sector is made for it.
- **Page:** change the page title, the time zone used for times, how often it checks during trading hours, and the daily AI ceiling.
- **API key:** get help adding your key. The button opens GitHub's secrets page, where you paste the key. **The key is never typed into the Settings page.** It goes straight into GitHub's locked Secrets, so it stays private even though the page is public.

**To save:** press **Save** at the bottom. Your page updates with the new settings about 3 to 5 minutes later. (This needs step 7. Without it, the page shows copy-and-paste steps instead.)

*Where are my settings kept?* In your GitHub repository as a variable called `BRIEF_CONFIG` (Settings → Secrets and variables → Actions → Variables). Variables aren't shown on the public code page and aren't copied when someone makes their own copy, so your watchlist and choices stay yours. `config.json` holds only neutral starter settings for new copies.

All times on the page are shown in 12-hour form (for example 4:30 PM).

## Collapse sections

Every section heading has a small **−** button. Tap it to fold that section away, and **+** to open it again. Each device remembers which sections you folded.

## Where the news comes from

Every run reads these free sources. Each one is optional: if one is down or blocks the request, the app skips it and carries on.

- **Headline feeds:** CNBC, MarketWatch, Wall Street Journal, Financial Times, Bloomberg, Nikkei Asia, TechCrunch, CoinDesk, The Block, Space.com, Spaceflight Now, The Quantum Insider, Canary Media and Mining.com. WSJ, FT, Bloomberg and Nikkei give headlines only because of their paywalls. The page says "headline only" when a story relies on one of them.
- **Reuters and AP:** they have no public feeds, so the app reads their headlines through Google News searches.
- **Every watchlist stock:** Yahoo Finance headlines, fetched a few stocks at a time. These include company press releases (Business Wire, GlobeNewswire, PR Newswire). If Yahoo refuses, the app searches Google News for those stocks instead.
- **Prices:** the market numbers and the movers chart come from price data, not from the AI, so they can't be made up. The app tries Yahoo Finance first, then Stooq, then CoinGecko for Bitcoin.
- **SEC filings (optional):** the SEC asks automated readers for a contact email. To turn on 8-K filings for your watchlist companies, add a GitHub variable named `SEC_CONTACT_EMAIL` with your email. It is sent only to the SEC.

**How to check which sources worked:** open the Actions tab, click the latest run, then **Write the brief**. The log lists how many sources worked and names any that failed. To add or remove a feed, edit the `feeds` list in `config.json`. Any RSS feed link works.

**Limits:**
- Yahoo Finance prices and the Google News searches are free but unofficial, so they could stop working without notice. If prices fail, the page still shows the news.
- Tested on GitHub on 2 December 2026: all headline feeds worked except SpaceNews, which blocks automated readers, so it was replaced with Space.com and Spaceflight Now (not yet tested). Yahoo Finance sometimes refuses requests from GitHub's servers. When it does, watchlist headlines come from Google News instead, and prices come from Stooq (and CoinGecko for Bitcoin). The Stooq and CoinGecko backups have not been tested on GitHub yet.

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

## Importance scores and the filter

The AI gives every news item a score from 1 to 10, where 10 is the most important. This happens in the same single request, so it stays free.
- **All news, by importance** is a section listing every item collected that day, highest score first. Nothing is thrown away.
- The **filter** at the top, next to the language and theme buttons, has four buttons: **All**, **High 7–10**, **Medium 4–6** and **Low 1–3**.
  - Tap one level to see only that level.
  - Tap another level to add it.
  - Tap **All** to see everything again.
- The filter applies to Latest, What matters today and All news. The watchlist always shows in full.
- Each item shows its score in a small box. Filled boxes are 7 to 10, outlined boxes are 4 to 6, and grey boxes are 1 to 3.
- Your filter choice is remembered on each device.
- The scoring rules are in `prompt/rules.md` under "Importance scores", in plain English. Change them there if you want the AI to score differently.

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

- **GitHub's timer can run 5 to 30 minutes late** when GitHub is busy, and on very busy days GitHub may skip a 10-minute check. The app allows for this. The next check catches up.
- **The holiday list** in `app/generate.py` covers 2026 and 2027. Check it once a year.
- **If Gemini is busy** (Google sometimes says "high demand"), the app tries other Flash and Flash-Lite models and waits a few minutes between rounds. If all of them stay busy, it still publishes the newest headlines with a short note at the top, and adds the AI summaries at the next successful check.
- **If a run fails completely**, the old page stays up, and GitHub emails you about the failure.
- **The quality depends on the AI you pick**, but every AI works from the same collected news, so the facts and links are the same whichever one you use.
- **Nothing here is investment advice.** "Why it matters" lines are the AI's analysis.

## What's in the folder

```
.github/workflows/brief.yml   the timer (every 10 minutes on weekdays)
app/collect.py                reads the free news feeds and prices
app/generate.py               decides roundup or update, calls the AI, saves the result
app/providers.py              talks to Claude, ChatGPT or Gemini
app/render.py                 turns the result into the page
app/watchlist.py              reads your TradingView link or Yahoo watchlist.csv
template/page.html            the page design (same as your current brief)
template/settings.html        the Settings page
template/welcome.html         the page visitors see when the brief is password-locked
worker/index.js               the password lock and the Save button (runs on Cloudflare)
wrangler.jsonc                Cloudflare settings for the worker
prompt/rules.md               the rulebook the AI follows
config.json                   neutral starter settings for new copies (your own are saved by the Save button)
state/state.json              which headlines were already seen (created automatically)
site/                         the finished page (updated automatically)
sample/brief.sample.json      sample data, used for testing without a key
```

To try it on your own computer without a key: `AI_PROVIDER=mock python app/generate.py --mode roundup`
