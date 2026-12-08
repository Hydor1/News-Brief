// Cloudflare Worker in front of the brief page.
//
// What it does:
//   1. Owner sign-in. When the secret ADMIN_PASSWORD is set, only someone who
//      signed in with that password sees the brief and the Settings page.
//      Everyone else gets a welcome page that explains how to make their own
//      free copy. (No ADMIN_PASSWORD: the site stays public, as before.)
//   2. The Save button on the Settings page. It stores your settings in a
//      GitHub variable called BRIEF_CONFIG and starts a new run right away,
//      so you never edit files on GitHub by hand.
//
// Secrets to add in Cloudflare (Worker > Settings > Variables and Secrets):
//   ADMIN_PASSWORD  the password you'll type to sign in
//   GITHUB_TOKEN    a fine-grained GitHub token for your repository only,
//                   with "Variables" and "Actions" set to Read and write,
//                   and "Contents" set to Read-only
//   GITHUB_REPO     your repository, like  yourname/News-Brief
//
// Your AI key is never here. It stays in GitHub Secrets.

const COOKIE = "nb_owner";
const MAX_CONFIG_BYTES = 45000; // GitHub variables hold up to 48 KB
const enc = new TextEncoder();

export default {
  // Cloudflare's timer (see "triggers" in wrangler.jsonc). GitHub's own timer
  // often skips or delays runs, so this starts the brief workflow reliably.
  // It sends mode "auto": the app itself decides whether it's time for the
  // roundup, a check, or nothing, and only asks the AI when there is new news.
  async scheduled(event, env, ctx) {
    if (setupProblem(env)) {
      console.log("Timer: GITHUB_TOKEN or GITHUB_REPO missing; nothing started.");
      return;
    }
    ctx.waitUntil(startRun(env, "auto").then((r) => console.log("Timer:", r.started ? "run started" : r.note)));
  },

  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;
    const locked = Boolean(env.ADMIN_PASSWORD);

    if (path === "/login") return locked ? login(request, env) : Response.redirect(url.origin + "/", 302);
    if (path === "/logout") return logout(url);

    const owner = locked && (await isOwner(request, env));

    if (path.startsWith("/api/")) {
      // Saving settings always needs the password, even if the page itself is public.
      if (!locked) return json({ error: "Saving from this page is not set up. Add ADMIN_PASSWORD, GITHUB_TOKEN and GITHUB_REPO in Cloudflare." }, 404);
      if (!owner) return json({ error: "Please sign in again." }, 401);
      if (path === "/api/config" && request.method === "GET") return getConfig(env);
      if (path === "/api/config" && request.method === "POST") return saveConfig(request, env, url);
      if (path === "/api/whoami") return json({ owner: true, repo: env.GITHUB_REPO || "" });
      return json({ error: "Not found" }, 404);
    }

    if (locked && !owner) return welcome(request, env, url);
    return env.ASSETS.fetch(request);
  },
};

// ------------------------------------------------------------------ sign-in
async function ownerToken(env) {
  const key = await crypto.subtle.importKey("raw", enc.encode(env.ADMIN_PASSWORD), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const sig = await crypto.subtle.sign("HMAC", key, enc.encode("news-brief-owner-v1"));
  return [...new Uint8Array(sig)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function sameText(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

function readCookie(request, name) {
  const all = request.headers.get("Cookie") || "";
  for (const part of all.split(";")) {
    const [k, ...v] = part.trim().split("=");
    if (k === name) return v.join("=");
  }
  return "";
}

async function isOwner(request, env) {
  const got = readCookie(request, COOKIE);
  return got ? sameText(got, await ownerToken(env)) : false;
}

async function login(request, env) {
  const url = new URL(request.url);
  if (request.method === "POST") {
    const form = await request.formData();
    const pw = String(form.get("password") || "");
    // Compare HMACs so the check takes the same time whatever was typed.
    const typed = await (async () => {
      const key = await crypto.subtle.importKey("raw", enc.encode(pw || " "), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
      const sig = await crypto.subtle.sign("HMAC", key, enc.encode("news-brief-owner-v1"));
      return [...new Uint8Array(sig)].map((b) => b.toString(16).padStart(2, "0")).join("");
    })();
    const real = await ownerToken(env);
    if (pw && sameText(typed, real)) {
      const next = safeNext(String(form.get("next") || "/"));
      return new Response(null, {
        status: 303,
        headers: {
          Location: url.origin + next,
          "Set-Cookie": `${COOKIE}=${real}; Path=/; Max-Age=${60 * 60 * 24 * 60}; HttpOnly; Secure; SameSite=Strict`,
          "Cache-Control": "no-store",
        },
      });
    }
    await new Promise((r) => setTimeout(r, 1200)); // slows down password guessing
    return html(loginPage(url.searchParams.get("next") || "/", true), 401);
  }
  return html(loginPage(url.searchParams.get("next") || "/", false));
}

function logout(url) {
  return new Response(null, {
    status: 303,
    headers: { Location: url.origin + "/", "Set-Cookie": `${COOKIE}=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Strict`, "Cache-Control": "no-store" },
  });
}

function safeNext(n) {
  return /^\/(?!\/)[\w\-./?=&%]*$/.test(n) ? n : "/";
}

async function welcome(request, env, url) {
  let page = "";
  try {
    const r = await env.ASSETS.fetch(new Request(url.origin + "/welcome", { headers: request.headers }));
    if (r.ok) page = await r.text();
  } catch (e) {}
  if (!page) page = "<!doctype html><meta charset=utf-8><title>News brief</title><p>This is a private news brief. <a href='/login'>Owner sign-in</a></p>";
  const repo = /^[\w.-]+\/[\w.-]+$/.test(env.GITHUB_REPO || "") ? env.GITHUB_REPO : "";
  page = page.replaceAll("__REPO__", repo).replaceAll("__NEXT__", encodeURIComponent(safeNext(url.pathname + url.search)));
  return html(page, 200);
}

// ------------------------------------------------------------ settings API
function gh(env, path, init = {}) {
  return fetch(`https://api.github.com/repos/${env.GITHUB_REPO}${path}`, {
    ...init,
    headers: {
      Authorization: `Bearer ${env.GITHUB_TOKEN}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "news-brief-worker",
      ...(init.body ? { "Content-Type": "application/json" } : {}),
      ...(init.headers || {}),
    },
  });
}

function setupProblem(env) {
  if (!env.GITHUB_TOKEN) return "GITHUB_TOKEN is missing in Cloudflare.";
  if (!/^[\w.-]+\/[\w.-]+$/.test(env.GITHUB_REPO || "")) return "GITHUB_REPO is missing in Cloudflare (it should look like yourname/News-Brief).";
  return "";
}

async function ghError(r, what) {
  let msg = "";
  try { msg = (await r.json()).message || ""; } catch (e) {}
  if (r.status === 401) return `${what}: GitHub didn't accept the token. It may have expired; make a new one and update GITHUB_TOKEN in Cloudflare.`;
  if (r.status === 403) return `${what}: the token isn't allowed to do this. Check it has Variables and Actions set to "Read and write".`;
  if (r.status === 404) return `${what}: GitHub couldn't find the repository. Check GITHUB_REPO, and that the token was made for that repository.`;
  return `${what}: GitHub said ${r.status} ${msg}`.trim();
}

async function getVar(env, name) {
  const r = await gh(env, `/actions/variables/${name}`);
  if (r.status === 404) return null;
  if (!r.ok) throw new Error(await ghError(r, "Reading your settings"));
  return (await r.json()).value;
}

async function getConfig(env) {
  const problem = setupProblem(env);
  if (problem) return json({ error: problem }, 500);
  try {
    let source = "saved";
    let text = await getVar(env, "BRIEF_CONFIG");
    if (!text) {
      // Nothing saved yet: start from the repository's config.json.
      source = "starter";
      const r = await gh(env, "/contents/config.json", { headers: { Accept: "application/vnd.github.raw+json" } });
      if (!r.ok) throw new Error(await ghError(r, "Reading config.json"));
      text = await r.text();
    }
    const cfg = JSON.parse(text);
    // Older setups kept the TradingView link in a separate GitHub variable.
    if (!cfg.watchlist_source_url) {
      const old = await getVar(env, "WATCHLIST_URL").catch(() => null);
      if (old) cfg.watchlist_source_url = old;
    }
    cfg.github_repo = env.GITHUB_REPO;
    return json({ config: cfg, source });
  } catch (e) {
    return json({ error: String(e.message || e) }, 502);
  }
}

async function saveConfig(request, env, url) {
  // Only accept saves sent from this site's own Settings page.
  const origin = request.headers.get("Origin");
  if (origin && origin !== url.origin) return json({ error: "Wrong origin." }, 403);
  const problem = setupProblem(env);
  if (problem) return json({ error: problem }, 500);

  let cfg;
  try {
    cfg = await request.json();
  } catch (e) {
    return json({ error: "The settings were not valid." }, 400);
  }
  if (!cfg || typeof cfg !== "object" || Array.isArray(cfg)) return json({ error: "The settings were not valid." }, 400);
  if (!Array.isArray(cfg.feeds) || !Array.isArray(cfg.sectors)) return json({ error: "The settings are missing sources or sectors." }, 400);
  if (/AIza[0-9A-Za-z_-]{30,}|(?<![A-Za-z0-9])sk-(?:ant-)?[A-Za-z0-9_-]{30,}/.test(JSON.stringify(cfg))) {
    return json({ error: "That looks like an API key. Keys never go in settings; add yours in GitHub Secrets as AI_API_KEY." }, 400);
  }
  cfg.setup_done = true;
  const value = JSON.stringify(cfg);
  if (enc.encode(value).length > MAX_CONFIG_BYTES) return json({ error: "Your settings are too large (GitHub allows 48 KB). Remove some sources." }, 400);

  // Update the variable, or create it the first time.
  let r = await gh(env, "/actions/variables/BRIEF_CONFIG", { method: "PATCH", body: JSON.stringify({ name: "BRIEF_CONFIG", value }) });
  if (r.status === 404) r = await gh(env, "/actions/variables", { method: "POST", body: JSON.stringify({ name: "BRIEF_CONFIG", value }) });
  if (!r.ok) return json({ error: await ghError(r, "Saving") }, 502);

  // Start a run now so the page shows the new settings in a few minutes.
  const r2 = await startRun(env, "update");
  return json({ ok: true, started: r2.started, note: r2.note });
}

async function startRun(env, mode) {
  try {
    const info = await gh(env, "");
    const branch = info.ok ? (await info.json()).default_branch || "main" : "main";
    const d = await gh(env, "/actions/workflows/brief.yml/dispatches", { method: "POST", body: JSON.stringify({ ref: branch, inputs: { mode } }) });
    if (d.status === 204 || d.ok) return { started: true, note: "" };
    return { started: false, note: await ghError(d, "Starting the update") };
  } catch (e) {
    return { started: false, note: String(e.message || e) };
  }
}

// ----------------------------------------------------------------- helpers
function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), { status, headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" } });
}

function html(body, status = 200) {
  return new Response(body, {
    status,
    headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store", "X-Robots-Tag": "noindex", "Referrer-Policy": "same-origin" },
  });
}

function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function loginPage(next, wrong) {
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>Sign in</title>
<style>:root{color-scheme:light dark;--bg:light-dark(#fff,#120d0b);--ink:light-dark(#111,#f3ece8);--mute:light-dark(#5d5753,#b3a8a2);--rule:light-dark(#e4dfdc,#332823);--acc:light-dark(#e63d12,#ff6a42)}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 system-ui,sans-serif}
main{max-width:420px;margin:12vh auto;padding:0 16px}h1{font:800 36px/1.1 "Arial Narrow",sans-serif;letter-spacing:-.02em;margin:0 0 8px}
p{color:var(--mute);margin:0 0 20px}label{display:block;font-weight:600;margin-bottom:6px}
input{width:100%;font:inherit;padding:12px;border:1.5px solid var(--rule);background:var(--bg);color:var(--ink)}input:focus{outline:2px solid var(--acc);border-color:var(--ink)}
button{margin-top:14px;min-height:46px;width:100%;font:600 16px system-ui,sans-serif;background:var(--ink);color:var(--bg);border:0;cursor:pointer}button:hover{background:var(--acc)}
.err{color:var(--acc);font-weight:600}a{color:inherit}</style></head><body><main>
<h1>Owner sign-in</h1><p>Type the password you set in Cloudflare as <b>ADMIN_PASSWORD</b>.</p>
${wrong ? '<p class="err" role="alert">That password is not right. Try again.</p>' : ""}
<form method="post" action="/login"><input type="hidden" name="next" value="${esc(safeNext(next))}">
<label for="pw">Password</label><input id="pw" name="password" type="password" autocomplete="current-password" required autofocus>
<button type="submit">Sign in</button></form><p style="margin-top:24px"><a href="/">← Back</a></p></main></body></html>`;
}
