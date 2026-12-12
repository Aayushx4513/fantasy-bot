import asyncio, hashlib, hmac, json, os, threading, time
from urllib.parse import parse_qsl
from flask import request, jsonify, Response

_loop = None
_pool = None
_cfg = {}

TOPS = {
    "richest": ("users", "balance"),
    "runs": ("cricket_stats", "runs"),
    "wickets": ("cricket_stats", "wickets"),
    "wins": ("cricket_stats", "wins"),
    "highest": ("cricket_stats", "highest_score"),
    "ducks": ("cricket_stats", "ducks"),
}

def _start_loop():
    global _loop
    _loop = asyncio.new_event_loop()
    threading.Thread(target=_loop.run_forever, daemon=True).start()

def _run(coro, timeout=15):
    return asyncio.run_coroutine_threadsafe(coro, _loop).result(timeout=timeout)

async def _get_pool():
    global _pool
    if _pool is None:
        import asyncpg
        _pool = await asyncpg.create_pool(_cfg["dsn"], min_size=1, max_size=3, statement_cache_size=0,
                                          command_timeout=15, max_inactive_connection_lifetime=60)
    return _pool

async def _fetchrow(q, *a):
    p = await _get_pool()
    async with p.acquire(timeout=10) as c:
        return await c.fetchrow(q, *a)

async def _fetch(q, *a):
    p = await _get_pool()
    async with p.acquire(timeout=10) as c:
        return await c.fetch(q, *a)

async def _fetchval(q, *a):
    p = await _get_pool()
    async with p.acquire(timeout=10) as c:
        return await c.fetchval(q, *a)

def verify_init_data(init_data, token, max_age=86400):
    """Telegram WebApp initData check. Returns the user dict or None."""
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
        got = pairs.pop("hash", None)
        if not got:
            return None
        check = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
        secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        want = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(want, got):
            return None
        if time.time() - int(pairs.get("auth_date", "0")) > max_age:
            return None
        user = json.loads(pairs.get("user", "{}"))
        return user if user.get("id") else None
    except Exception:
        return None

def _auth():
    return verify_init_data(request.headers.get("X-Init-Data", ""), _cfg["token"])

def _json(data, code=200):
    r = jsonify(data)
    r.status_code = code
    r.headers["Cache-Control"] = "no-store"
    return r

async def _safe(coro, default=None):
    try:
        return await coro
    except Exception as e:
        print(f"miniapp query error: {e}")
        return default

async def _me(uid, tg_name):
    u = await _safe(_fetchrow("SELECT name, balance, points, won, total FROM users WHERE user_id = $1", uid))
    if not u:
        return {"registered": False}
    bank = await _safe(_fetchval("SELECT balance FROM bank WHERE user_id = $1", uid), 0) or 0
    s = await _safe(_fetchrow("SELECT runs, wickets, wins, losses, highest_score, ducks FROM cricket_stats WHERE user_id = $1", uid))
    st = dict(s) if s else {"runs": 0, "wickets": 0, "wins": 0, "losses": 0, "highest_score": 0, "ducks": 0}
    ranks = {}
    mine = {"richest": u["balance"], "runs": st["runs"], "wickets": st["wickets"], "wins": st["wins"],
            "highest": st["highest_score"], "ducks": st["ducks"]}
    for k, (tbl, col) in TOPS.items():
        if k == "ducks":
            continue
        n = await _safe(_fetchval(f"SELECT 1 + COUNT(*) FROM {tbl} WHERE {col} > $1", int(mine[k] or 0)))
        ranks[k] = int(n) if n else None
    ach = await _safe(_fetch("SELECT achievement FROM achievements WHERE user_id = $1", uid), [])
    return {"registered": True, "id": uid, "name": u["name"] or tg_name, "balance": int(u["balance"] or 0),
            "bank": int(bank), "points": int(u["points"] or 0), "won": int(u["won"] or 0), "total": int(u["total"] or 0),
            "stats": st, "ranks": ranks, "achievements": [r["achievement"] for r in ach]}

async def _top(kind, uid):
    tbl, col = TOPS[kind]
    rows = await _fetch(f"SELECT user_id, name, {col} AS v FROM {tbl} WHERE {col} > 0 ORDER BY {col} DESC LIMIT 20")
    return [{"rank": i + 1, "name": (r["name"] or "Player"), "value": int(r["v"]), "me": r["user_id"] == uid}
            for i, r in enumerate(rows)]

def setup_miniapp(flask_app, token, database_url):
    _cfg["token"], _cfg["dsn"] = token, database_url
    _start_loop()

    @flask_app.route("/app")
    def miniapp_page():
        r = Response(INDEX_HTML, mimetype="text/html")
        r.headers["Cache-Control"] = "no-store"
        return r

    @flask_app.route("/api/me")
    def api_me():
        u = _auth()
        if not u:
            return _json({"error": "auth"}, 401)
        try:
            return _json(_run(_me(u["id"], u.get("first_name", "Player"))))
        except Exception as e:
            print(f"miniapp /api/me error: {e}")
            return _json({"error": "server"}, 500)

    @flask_app.route("/api/top")
    def api_top():
        u = _auth()
        if not u:
            return _json({"error": "auth"}, 401)
        kind = request.args.get("kind", "richest")
        if kind not in TOPS:
            return _json({"error": "bad kind"}, 400)
        try:
            return _json({"kind": kind, "rows": _run(_top(kind, u["id"]))})
        except Exception as e:
            print(f"miniapp /api/top error: {e}")
            return _json({"error": "server"}, 500)

def make_app_command():
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
    async def app_cmd(update, context):
        base = os.environ.get("RENDER_EXTERNAL_URL") or "https://fantasy-bot-2-z3ch.onrender.com"
        url = base.rstrip("/") + "/app"
        if update.effective_chat.type == "private":
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("🏏 Open CL App", web_app=WebAppInfo(url=url))]])
            await update.message.reply_text("📱 Your CL Bot app — profile, stats, leaderboards and wallet.", reply_markup=kb)
        else:
            me = await context.bot.get_me()
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("📱 Open in private chat", url=f"https://t.me/{me.username}")]])
            await update.message.reply_text("📱 Send /app to me in private chat to open the CL app.", reply_markup=kb)
    return app_cmd

INDEX_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover,user-scalable=no">
<title>CL Bot</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
:root{--bg:#070b1f;--bg2:#0d1640;--card:#111a4a;--line:#2a3a8a;--gold:#ffc83d;--gold2:#ff9d00;--txt:#f4f6ff;--mut:#8f9bd1;--ok:#43d17a;--bad:#ff5d6c}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;background:var(--bg);color:var(--txt);font-family:-apple-system,"Segoe UI",Roboto,sans-serif}
body{min-height:100vh;background:radial-gradient(1200px 500px at 50% -10%,#1b2a7a 0%,transparent 60%),var(--bg);padding:16px 16px 92px}
h1,h2,h3{margin:0}
.top{display:flex;align-items:center;gap:14px;margin:6px 0 18px}
.av{width:58px;height:58px;border-radius:50%;display:grid;place-items:center;font-weight:900;font-size:26px;color:#1a1200;background:linear-gradient(145deg,var(--gold),var(--gold2));box-shadow:0 0 0 3px #0d1640,0 0 0 5px var(--gold)}
.nm{font-size:20px;font-weight:800;line-height:1.15;word-break:break-word}.sub{color:var(--mut);font-size:13px;margin-top:2px}
.hero{border-radius:20px;padding:18px;background:linear-gradient(135deg,#1c2a7c,#101a55);border:1px solid var(--line);box-shadow:0 10px 30px #0008}
.lbl{color:var(--mut);font-size:12px;letter-spacing:.08em;text-transform:uppercase}
.big{font-size:38px;font-weight:900;margin:4px 0 2px;color:var(--gold);letter-spacing:-.5px}
.row{display:flex;gap:10px}.row>*{flex:1}
.mini{background:#0b1240;border:1px solid var(--line);border-radius:14px;padding:12px}
.mini b{display:block;font-size:20px;margin-top:2px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:14px}
.tile{background:linear-gradient(160deg,#142066,#0c1342);border:1px solid var(--line);border-radius:16px;padding:14px;text-align:center}
.tile .ic{font-size:26px}.tile .v{font-size:30px;font-weight:900;margin:2px 0}.tile .k{color:var(--gold);font-size:12px;font-weight:800;letter-spacing:.1em}
.sec{margin:20px 0 8px;font-size:13px;color:var(--mut);letter-spacing:.08em;text-transform:uppercase}
.chips{display:flex;gap:8px;overflow-x:auto;padding-bottom:6px;scrollbar-width:none}.chips::-webkit-scrollbar{display:none}
.chip{flex:none;padding:8px 14px;border-radius:999px;border:1px solid var(--line);background:#0b1240;color:var(--txt);font-weight:700;font-size:13px}
.chip.on{background:linear-gradient(145deg,var(--gold),var(--gold2));color:#1a1200;border-color:transparent}
.list{margin-top:10px;display:flex;flex-direction:column;gap:8px}
.li{display:flex;align-items:center;gap:12px;background:#0b1240;border:1px solid var(--line);border-radius:14px;padding:11px 14px}
.li.me{border-color:var(--gold);box-shadow:0 0 0 1px var(--gold) inset}
.rk{width:30px;text-align:center;font-weight:900;color:var(--mut)}.li:nth-child(1) .rk{color:#ffd54a}.li:nth-child(2) .rk{color:#d5dbe8}.li:nth-child(3) .rk{color:#e09a5a}
.ln{flex:1;min-width:0;font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.lv{font-weight:900;color:var(--gold)}
.badge{display:inline-block;margin:4px 6px 0 0;padding:6px 10px;border-radius:10px;background:#0b1240;border:1px solid var(--line);font-size:13px}
.rank{display:flex;justify-content:space-between;padding:10px 0;border-bottom:1px solid #1d2a6e}.rank:last-child{border:0}.rank b{color:var(--gold)}
nav{position:fixed;left:0;right:0;bottom:0;display:flex;background:#080e2ae6;backdrop-filter:blur(10px);border-top:1px solid var(--line);padding:6px 8px calc(8px + env(safe-area-inset-bottom))}
nav button{flex:1;background:none;border:0;color:var(--mut);font-weight:700;font-size:11px;padding:6px 0;display:flex;flex-direction:column;align-items:center;gap:2px}
nav button i{font-style:normal;font-size:22px}nav button.on{color:var(--gold)}
.msg{text-align:center;color:var(--mut);padding:60px 20px;line-height:1.6}.sk{height:80px;border-radius:16px;background:linear-gradient(90deg,#0e1747,#16226a,#0e1747);background-size:200% 100%;animation:sh 1.2s infinite;margin-bottom:12px}
@keyframes sh{to{background-position:-200% 0}}.hide{display:none}
</style></head><body>
<div id="app"><div class="sk"></div><div class="sk"></div><div class="sk"></div></div>
<nav id="nav" class="hide">
<button data-t="home" class="on"><i>🏠</i>Home</button>
<button data-t="cricket"><i>🏏</i>Cricket</button>
<button data-t="top"><i>🏆</i>Top</button>
<button data-t="wallet"><i>💰</i>Wallet</button>
</nav>
<script>
const tg = window.Telegram && window.Telegram.WebApp;
if (tg) { try { tg.ready(); tg.expand(); tg.setHeaderColor("#070b1f"); tg.setBackgroundColor("#070b1f"); } catch(e){} }
const $ = s => document.querySelector(s);
const app = $("#app");
let ME = null, TAB = "home", KIND = "richest";
const fmt = n => Number(n||0).toLocaleString("en-IN");
const esc = s => String(s==null?"":s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
async function api(path){
  const r = await fetch(path, {headers: {"X-Init-Data": (tg && tg.initData) || ""}});
  if (!r.ok) throw new Error(r.status);
  return r.json();
}
function message(t){ app.innerHTML = '<div class="msg">'+t+'</div>'; $("#nav").classList.add("hide"); }
function initial(n){ const c = (String(n||"?").match(/[A-Za-z0-9]/)||["?"])[0]; return c.toUpperCase(); }
function ordinal(n){ return n ? "#"+fmt(n) : "-"; }
function viewHome(){
  const m = ME, s = m.stats;
  return '<div class="top"><div class="av">'+esc(initial(m.name))+'</div><div><div class="nm">'+esc(m.name)+'</div><div class="sub">ID '+m.id+'</div></div></div>'
  + '<div class="hero"><div class="lbl">Wallet balance</div><div class="big">'+fmt(m.balance)+'</div><div class="sub">Bank: '+fmt(m.bank)+' &nbsp;·&nbsp; Net worth: '+fmt(m.balance+m.bank)+'</div></div>'
  + '<div class="sec">Quick stats</div><div class="row">'
  + '<div class="mini"><span class="lbl">Runs</span><b>'+fmt(s.runs)+'</b></div>'
  + '<div class="mini"><span class="lbl">Wickets</span><b>'+fmt(s.wickets)+'</b></div>'
  + '<div class="mini"><span class="lbl">Wins</span><b>'+fmt(s.wins)+'</b></div></div>'
  + '<div class="sec">Your ranks</div><div class="mini">'
  + rankRow("Richest",m.ranks.richest)+rankRow("Top runs",m.ranks.runs)+rankRow("Top wickets",m.ranks.wickets)+rankRow("Most wins",m.ranks.wins)+rankRow("Highest score",m.ranks.highest)+'</div>';
}
function rankRow(k,v){ return '<div class="rank"><span>'+k+'</span><b>'+ordinal(v)+'</b></div>'; }
function viewCricket(){
  const s = ME.stats, t=[["🏏","RUNS",s.runs],["🎯","WICKETS",s.wickets],["🏆","HIGHEST",s.highest_score],["✅","WINS",s.wins],["❌","LOSSES",s.losses],["🦆","DUCKS",s.ducks]];
  const played = (s.wins||0)+(s.losses||0), wr = played ? Math.round(100*s.wins/played) : 0;
  return '<h2>Cricket stats</h2><div class="sub">Win rate '+wr+'% · '+played+' matches</div><div class="grid">'
   + t.map(x=>'<div class="tile"><div class="ic">'+x[0]+'</div><div class="v">'+fmt(x[2])+'</div><div class="k">'+x[1]+'</div></div>').join("")+'</div>'
   + '<div class="sec">Tip</div><div class="sub">Send /mycard in the bot to get your player card image.</div>';
}
const KINDS=[["richest","💰 Richest"],["runs","🏏 Runs"],["wickets","🎯 Wickets"],["wins","✅ Wins"],["highest","🏆 Highest"],["ducks","🦆 Ducks"]];
function viewTop(){
  return '<h2>Leaderboard</h2><div class="chips" style="margin-top:12px">'
   + KINDS.map(k=>'<button class="chip'+(k[0]===KIND?' on':'')+'" data-k="'+k[0]+'">'+k[1]+'</button>').join("")
   + '</div><div id="list" class="list"><div class="sk"></div><div class="sk"></div></div>';
}
async function loadTop(){
  try{
    const d = await api("/api/top?kind="+KIND);
    $("#list").innerHTML = d.rows.length ? d.rows.map(r=>'<div class="li'+(r.me?' me':'')+'"><div class="rk">'+r.rank+'</div><div class="ln">'+esc(r.name)+(r.me?' (you)':'')+'</div><div class="lv">'+fmt(r.value)+'</div></div>').join("")
      : '<div class="msg">No data yet.</div>';
  }catch(e){ $("#list").innerHTML='<div class="msg">Could not load. Try again.</div>'; }
}
function viewWallet(){
  const m = ME, win = m.total ? Math.round(100*m.won/m.total) : 0;
  return '<h2>Wallet</h2><div class="hero" style="margin-top:12px"><div class="lbl">Net worth</div><div class="big">'+fmt(m.balance+m.bank)+'</div></div>'
   + '<div class="row" style="margin-top:12px"><div class="mini"><span class="lbl">In hand</span><b>'+fmt(m.balance)+'</b></div><div class="mini"><span class="lbl">In bank</span><b>'+fmt(m.bank)+'</b></div></div>'
   + '<div class="row" style="margin-top:12px"><div class="mini"><span class="lbl">Points</span><b>'+fmt(m.points)+'</b></div><div class="mini"><span class="lbl">Games won</span><b>'+m.won+'/'+m.total+' ('+win+'%)</b></div></div>'
   + '<div class="sec">Achievements</div><div>'+(m.achievements.length? m.achievements.map(a=>'<span class="badge">🏅 '+esc(a)+'</span>').join("") : '<div class="sub">No achievements yet.</div>')+'</div>'
   + '<div class="sec">Coming soon</div><div class="sub">Spin, claim, bank deposit and games right inside the app.</div>';
}
function render(){
  if (TAB==="home") app.innerHTML = viewHome();
  else if (TAB==="cricket") app.innerHTML = viewCricket();
  else if (TAB==="wallet") app.innerHTML = viewWallet();
  else { app.innerHTML = viewTop(); loadTop(); }
  document.querySelectorAll("nav button").forEach(b=>b.classList.toggle("on", b.dataset.t===TAB));
  window.scrollTo(0,0);
}
document.addEventListener("click", e=>{
  const n = e.target.closest("nav button"); if (n && ME){ TAB=n.dataset.t; try{tg&&tg.HapticFeedback&&tg.HapticFeedback.selectionChanged()}catch(_){} render(); return; }
  const c = e.target.closest(".chip"); if (c){ KIND=c.dataset.k; render(); }
});
(async()=>{
  if (!tg || !tg.initData){ message("📱 Please open this app from the CL Bot in Telegram."); return; }
  try{
    ME = await api("/api/me");
    if (!ME.registered){ message("❌ You are not registered yet.<br>Send /start to the bot first."); return; }
    $("#nav").classList.remove("hide"); render();
  }catch(e){ message("⚠️ Could not load your data.<br>Please close and open the app again."); }
})();
</script></body></html>
"""
