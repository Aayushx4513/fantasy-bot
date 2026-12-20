import asyncio, hashlib, hmac, json, os, random, threading, time
from datetime import datetime, date, timedelta, timezone
from urllib.parse import parse_qsl
from flask import request, jsonify, Response, send_file
import io

IST = timezone(timedelta(hours=5, minutes=30))
_HERE = os.path.dirname(os.path.abspath(__file__))
_loop = None
_pool = None
_cfg = {}
_recent = {}
_avatars = {}

CLAIM_REWARD = 500
SPIN_MIN, SPIN_MAX = 1000, 10000
MIN_BANK = 100
MAX_AMT = 10 ** 12

TOPS = {
    "richest": ("users", "balance"),
    "runs": ("cricket_stats", "runs"),
    "wickets": ("cricket_stats", "wickets"),
    "wins": ("cricket_stats", "wins"),
    "highest": ("cricket_stats", "highest_score"),
    "ducks": ("cricket_stats", "ducks"),
}

# ---------------- loop / db ----------------
def _start_loop():
    global _loop
    _loop = asyncio.new_event_loop()
    threading.Thread(target=_loop.run_forever, daemon=True).start()

def _run(coro, timeout=20):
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

async def _tx(uid, fn):
    """Run fn(conn) in one transaction, serialised per user."""
    p = await _get_pool()
    async with p.acquire(timeout=10) as c:
        async with c.transaction():
            await c.execute("SELECT pg_advisory_xact_lock($1)", uid)
            return await fn(c)

async def _safe(coro, default=None):
    try:
        return await coro
    except Exception as e:
        print(f"miniapp query error: {e}")
        return default

async def _init_tables():
    await _safe(_run_sql("""CREATE TABLE IF NOT EXISTS bet_log (
        id SERIAL PRIMARY KEY, user_id BIGINT, team1 TEXT, team2 TEXT, bet_team TEXT,
        amount BIGINT, payout BIGINT, won INT, ts TIMESTAMPTZ DEFAULT NOW())"""))

async def _run_sql(q, *a):
    p = await _get_pool()
    async with p.acquire(timeout=10) as c:
        return await c.execute(q, *a)

# ---------------- auth ----------------
def verify_init_data(init_data, token, max_age=86400):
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

def _too_fast(uid, key, gap=1.0):
    now = time.time()
    k = (uid, key)
    if now - _recent.get(k, 0) < gap:
        return True
    _recent[k] = now
    return False

# ---------------- helpers ----------------
def _as_date(x):
    if x is None:
        return None
    if isinstance(x, datetime):
        return x.date()
    if isinstance(x, date):
        return x
    try:
        return date.fromisoformat(str(x)[:10])
    except Exception:
        return None

def _parse_dt(x):
    try:
        d = datetime.fromisoformat(str(x))
    except Exception:
        return None
    return d if d.tzinfo else d.replace(tzinfo=IST)

def interest_rate(bank_bal):
    if bank_bal <= 1000000:
        return 0.05
    if bank_bal <= 5000000:
        return 0.03
    if bank_bal <= 10000000:
        return 0.015
    if bank_bal <= 20000000:
        return 0.01
    return 0.005

def _midnight_ts_local():
    n = datetime.now()
    return int((datetime(n.year, n.month, n.day) + timedelta(days=1)).timestamp() - 0)

def _midnight_ts_ist():
    n = datetime.now(IST)
    return int((datetime(n.year, n.month, n.day, tzinfo=IST) + timedelta(days=1)).timestamp())
# ---------------- state ----------------
async def _me(uid, tg_name):
    u = await _safe(_fetchrow("SELECT name, balance, points, won, total FROM users WHERE user_id = $1", uid))
    if not u:
        return {"registered": False}
    brow = await _safe(_fetchrow("SELECT balance, last_interest FROM bank WHERE user_id = $1", uid))
    bank = int(brow["balance"] or 0) if brow else 0
    s = await _safe(_fetchrow("SELECT runs, wickets, wins, losses, highest_score, ducks FROM cricket_stats WHERE user_id = $1", uid))
    st = dict(s) if s else {"runs": 0, "wickets": 0, "wins": 0, "losses": 0, "highest_score": 0, "ducks": 0}
    st = {k: int(v or 0) for k, v in st.items()}
    ranks = {}
    mine = {"richest": int(u["balance"] or 0) + bank, "runs": st["runs"], "wickets": st["wickets"], "wins": st["wins"], "highest": st["highest_score"]}
    for k, v in mine.items():
        tbl, col = TOPS[k]
        if k == "richest":
            n = await _safe(_fetchval("SELECT 1 + COUNT(*) FROM (SELECT u.balance + COALESCE(b.balance, 0) AS t FROM users u LEFT JOIN bank b ON u.user_id = b.user_id) x WHERE t > $1", int(v or 0)))
        else:
            n = await _safe(_fetchval(f"SELECT 1 + COUNT(*) FROM {tbl} WHERE {col} > $1", int(v or 0)))
        ranks[k] = int(n) if n else None
    ach = await _safe(_fetch("SELECT achievement FROM achievements WHERE user_id = $1", uid), [])
    last_claim = _as_date(await _safe(_fetchval("SELECT last_claim FROM claim WHERE user_id = $1", uid)))
    last_spin = _as_date(await _safe(_fetchval("SELECT last_claim FROM spin WHERE user_id = $1", uid)))
    claim_ok = last_claim != datetime.now(IST).date()
    spin_ok = last_spin != datetime.now(IST).date()
    nxt = None
    if brow and brow["last_interest"]:
        d = _parse_dt(brow["last_interest"])
        if d:
            nxt = int((d + timedelta(hours=24)).timestamp())
    int_ready = bool(brow) and (nxt is None or time.time() >= nxt) and bank > 0
    return {"registered": True, "id": uid, "name": u["name"] or tg_name, "balance": int(u["balance"] or 0),
            "bank": bank, "points": int(u["points"] or 0), "won": int(u["won"] or 0), "total": int(u["total"] or 0),
            "stats": st, "ranks": ranks, "achievements": [r["achievement"] for r in ach],
            "claim": {"ok": claim_ok, "reward": CLAIM_REWARD, "next": None if claim_ok else _midnight_ts_ist()},
            "spin": {"ok": spin_ok, "min": SPIN_MIN, "max": SPIN_MAX, "next": None if spin_ok else _midnight_ts_ist()},
            "interest": {"ready": int_ready, "next": nxt, "rate": interest_rate(bank), "est": int(bank * interest_rate(bank))}}

async def _top(kind, uid):
    tbl, col = TOPS[kind]
    if kind == "richest":
        rows = await _fetch("SELECT u.user_id, u.name, u.balance + COALESCE(b.balance, 0) AS v FROM users u LEFT JOIN bank b ON u.user_id = b.user_id ORDER BY v DESC LIMIT 20")
        rows = [r for r in rows if (r["v"] or 0) > 0]
    else:
        rows = await _fetch(f"SELECT user_id, name, {col} AS v FROM {tbl} WHERE {col} > 0 ORDER BY {col} DESC LIMIT 20")
    return [{"rank": i + 1, "id": r["user_id"], "name": (r["name"] or "Player"), "value": int(r["v"]), "me": r["user_id"] == uid}
            for i, r in enumerate(rows)]

# ---------------- actions (same rules as the bot commands) ----------------
async def _a_claim(uid):
    async def fn(c):
        if not await c.fetchval("SELECT 1 FROM users WHERE user_id = $1", uid):
            return {"error": "Send /start to the bot first."}
        today = datetime.now(IST).date()
        if _as_date(await c.fetchval("SELECT last_claim FROM claim WHERE user_id = $1", uid)) == today:
            return {"error": "Already claimed today. Come back tomorrow."}
        await c.execute("INSERT INTO claim (user_id, last_claim) VALUES ($1, $2) ON CONFLICT (user_id) DO UPDATE SET last_claim = $2", uid, today)
        await c.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", CLAIM_REWARD, uid)
        bal = await c.fetchval("SELECT balance FROM users WHERE user_id = $1", uid)
        return {"ok": True, "reward": CLAIM_REWARD, "balance": int(bal)}
    return await _tx(uid, fn)

async def _a_spin(uid):
    async def fn(c):
        if not await c.fetchval("SELECT 1 FROM users WHERE user_id = $1", uid):
            return {"error": "Send /start to the bot first."}
        now = datetime.now(IST)
        last = await c.fetchval("SELECT last_claim FROM spin WHERE user_id = $1", uid)
        if last:
            d = _parse_dt(last)
            if d and d.astimezone(IST).date() == now.date():
                return {"error": "Already spun today. Come back tomorrow."}
        amount = random.randint(SPIN_MIN, SPIN_MAX)
        await c.execute("INSERT INTO spin (user_id, last_claim) VALUES ($1, $2) ON CONFLICT (user_id) DO UPDATE SET last_claim = $2", uid, now.isoformat())
        await c.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", amount, uid)
        bal = await c.fetchval("SELECT balance FROM users WHERE user_id = $1", uid)
        return {"ok": True, "amount": amount, "balance": int(bal)}
    return await _tx(uid, fn)

async def _a_bank(uid, kind, amount):
    async def fn(c):
        if not await c.fetchval("SELECT 1 FROM users WHERE user_id = $1", uid):
            return {"error": "Send /start to the bot first."}
        await c.execute("INSERT INTO bank (user_id, balance, last_interest) VALUES ($1, 0, $2) ON CONFLICT (user_id) DO NOTHING", uid, datetime.now(IST).isoformat())
        wallet = int(await c.fetchval("SELECT balance FROM users WHERE user_id = $1", uid))
        bank = int(await c.fetchval("SELECT balance FROM bank WHERE user_id = $1", uid))
        if kind == "deposit":
            if wallet < amount:
                return {"error": f"Not enough in wallet. You have {wallet:,}."}
            await c.execute("UPDATE users SET balance = balance - $1 WHERE user_id = $2", amount, uid)
            await c.execute("UPDATE bank SET balance = balance + $1 WHERE user_id = $2", amount, uid)
            wallet, bank = wallet - amount, bank + amount
        else:
            if bank < amount:
                return {"error": f"Not enough in bank. You have {bank:,}."}
            await c.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", amount, uid)
            await c.execute("UPDATE bank SET balance = balance - $1 WHERE user_id = $2", amount, uid)
            wallet, bank = wallet + amount, bank - amount
        return {"ok": True, "balance": wallet, "bank": bank}
    return await _tx(uid, fn)

async def _a_interest(uid):
    async def fn(c):
        if not await c.fetchval("SELECT 1 FROM users WHERE user_id = $1", uid):
            return {"error": "Send /start to the bot first."}
        now = datetime.now(IST)
        await c.execute("INSERT INTO bank (user_id, balance, last_interest) VALUES ($1, 0, $2) ON CONFLICT (user_id) DO NOTHING", uid, now.isoformat())
        row = await c.fetchrow("SELECT balance, last_interest FROM bank WHERE user_id = $1", uid)
        bal = int(row["balance"] or 0)
        d = _parse_dt(row["last_interest"]) if row["last_interest"] else None
        if d and now < d + timedelta(hours=24):
            return {"error": "Interest is not ready yet."}
        if bal <= 0:
            return {"error": "Deposit something in the bank first."}
        rate = interest_rate(bal)
        interest = int(bal * rate)
        await c.execute("UPDATE bank SET balance = $1, last_interest = $2 WHERE user_id = $3", bal + interest, now.isoformat(), uid)
        return {"ok": True, "rate": rate, "interest": interest, "bank": bal + interest}
    return await _tx(uid, fn)

# ---------------- compare / search / bets ----------------
async def _stats_of(pid):
    r = await _fetchrow("SELECT name, runs, wickets, wins, losses, highest_score, ducks FROM cricket_stats WHERE user_id = $1", pid)
    if not r:
        return None
    d = dict(r)
    name = d.pop("name", None) or "Player"
    return {"id": pid, "name": name, "stats": {k: int(v or 0) for k, v in d.items()}}

async def _search(q):
    q = q.strip()[:30]
    if not q:
        return []
    rows = await _fetch("SELECT user_id, name FROM cricket_stats WHERE CAST(user_id AS TEXT) = $1 OR LOWER(COALESCE(name, '')) LIKE $2 ORDER BY runs DESC LIMIT 8",
                        q, "%" + q.lower().replace("%", "").replace("_", "") + "%")
    return [{"id": r["user_id"], "name": r["name"] or "Player"} for r in rows]

async def _bets(uid):
    active = await _safe(_fetch("SELECT m.team1, m.team2, b.team, b.amount, m.locked FROM bets b JOIN matches m ON b.match_id = m.id WHERE b.user_id = $1 ORDER BY b.id DESC", uid), [])
    hist = await _safe(_fetch("SELECT team1, team2, bet_team, amount, payout, won, ts FROM bet_log WHERE user_id = $1 ORDER BY id DESC LIMIT 30", uid), [])
    summ = await _safe(_fetchrow("SELECT COUNT(*) AS n, COALESCE(SUM(won), 0) AS w, COALESCE(SUM(payout - amount), 0) AS net, COALESCE(SUM(amount), 0) AS staked FROM bet_log WHERE user_id = $1", uid))
    n = int(summ["n"]) if summ else 0
    w = int(summ["w"]) if summ else 0
    return {"active": [{"t1": r["team1"], "t2": r["team2"], "pick": r["team"], "amount": int(r["amount"]), "locked": bool(r["locked"])} for r in active],
            "history": [{"t1": r["team1"], "t2": r["team2"], "pick": r["bet_team"], "amount": int(r["amount"]), "payout": int(r["payout"]),
                         "won": bool(r["won"]), "ts": str(r["ts"])[:16]} for r in hist],
            "summary": {"bets": n, "won": w, "lost": n - w, "net": int(summ["net"]) if summ else 0, "staked": int(summ["staked"]) if summ else 0}}

# ---------------- card ----------------
def _tg_api(method, **params):
    import urllib.request, urllib.parse
    url = f"https://api.telegram.org/bot{_cfg['token']}/{method}?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=8) as r:
        return json.loads(r.read())

def _avatar_bytes(uid):
    hit = _avatars.get(uid)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    data = None
    try:
        ph = _tg_api("getUserProfilePhotos", user_id=uid, limit=1)
        photos = ph.get("result", {}).get("photos", [])
        if photos:
            fid = photos[0][-1]["file_id"]
            fp = _tg_api("getFile", file_id=fid)["result"]["file_path"]
            import urllib.request
            with urllib.request.urlopen(f"https://api.telegram.org/file/bot{_cfg['token']}/{fp}", timeout=10) as r:
                data = r.read()
    except Exception as e:
        print(f"miniapp avatar error: {e}")
    _avatars[uid] = (time.time(), data)
    return data

_card_cache = {}
CARD_TTL = 600

def _make_card(uid, name):
    hit = _card_cache.get(uid)
    if hit and time.time() - hit[0] < CARD_TTL:
        return hit[1], 0
    st = _run(_fetchrow("SELECT * FROM cricket_stats WHERE user_id = $1", uid))
    import mycard
    buf = mycard.build_card(name, dict(st) if st else {}, _avatar_bytes(uid), uid)
    data = buf.getvalue()
    _card_cache[uid] = (time.time(), data)
    return data, 0

def _send_photo(uid, data, caption):
    import httpx
    r = httpx.post(f"https://api.telegram.org/bot{_cfg['token']}/sendPhoto", data={"chat_id": uid, "caption": caption},
                   files={"photo": ("card.jpg", data, "image/jpeg")}, timeout=20)
    return r.status_code == 200

# ---------------- routes ----------------
def setup_miniapp(flask_app, token, database_url):
    _cfg["token"], _cfg["dsn"] = token, database_url
    _start_loop()
    try:
        _run(_init_tables())
    except Exception as e:
        print(f"miniapp init error: {e}")

    def guard(fn):
        def wrapper(*a, **k):
            u = _auth()
            if not u:
                return _json({"error": "auth"}, 401)
            try:
                return fn(u, *a, **k)
            except Exception as e:
                import traceback
                print("miniapp route error:\n" + traceback.format_exc())
                return _json({"error": "Something went wrong. Try again."}, 500)
        wrapper.__name__ = fn.__name__
        return wrapper

    @flask_app.route("/app")
    def miniapp_page():
        with open(os.path.join(_HERE, "miniapp_ui.html"), encoding="utf-8") as f:
            r = Response(f.read(), mimetype="text/html")
        r.headers["Cache-Control"] = "no-store"
        return r

    @flask_app.route("/api/me")
    @guard
    def api_me(u):
        return _json(_run(_me(u["id"], u.get("first_name", "Player"))))

    @flask_app.route("/api/top")
    @guard
    def api_top(u):
        kind = request.args.get("kind", "richest")
        if kind not in TOPS:
            return _json({"error": "bad kind"}, 400)
        return _json({"kind": kind, "rows": _run(_top(kind, u["id"]))})

    def action(name, coro_fn):
        def view(u):
            if _too_fast(u["id"], name):
                return _json({"error": "Too fast. Wait a second."}, 429)
            res = _run(coro_fn(u))
            return _json(res, 400 if res.get("error") else 200)
        view.__name__ = "act_" + name
        flask_app.route("/api/" + name, methods=["POST"])(guard(view))

    action("claim", lambda u: _a_claim(u["id"]))
    action("spin", lambda u: _a_spin(u["id"]))
    action("interest", lambda u: _a_interest(u["id"]))

    @flask_app.route("/api/bank", methods=["POST"])
    @guard
    def api_bank(u):
        if _too_fast(u["id"], "bank"):
            return _json({"error": "Too fast. Wait a second."}, 429)
        body = request.get_json(silent=True) or {}
        kind = body.get("kind")
        try:
            amount = int(body.get("amount"))
        except Exception:
            return _json({"error": "Enter a valid amount."}, 400)
        if kind not in ("deposit", "withdraw"):
            return _json({"error": "bad action"}, 400)
        if amount < MIN_BANK:
            return _json({"error": f"Minimum is {MIN_BANK} credits."}, 400)
        if amount > MAX_AMT:
            return _json({"error": "Amount too large."}, 400)
        res = _run(_a_bank(u["id"], kind, amount))
        return _json(res, 400 if res.get("error") else 200)

    @flask_app.route("/api/search")
    @guard
    def api_search(u):
        return _json({"rows": _run(_search(request.args.get("q", "")))})

    @flask_app.route("/api/compare")
    @guard
    def api_compare(u):
        try:
            other = int(request.args.get("id", ""))
        except Exception:
            return _json({"error": "bad id"}, 400)
        a, b = _run(_stats_of(u["id"])), _run(_stats_of(other))
        if not b:
            return _json({"error": "Player not found."}, 404)
        if not a:
            a = {"id": u["id"], "name": u.get("first_name", "You"), "stats": {k: 0 for k in b["stats"]}}
        return _json({"me": a, "other": b})

    @flask_app.route("/api/avatar")
    @guard
    def api_avatar(u):
        data = _avatar_bytes(u["id"])
        if not data:
            return _json({"error": "no photo"}, 404)
        r = Response(data, mimetype="image/jpeg")
        r.headers["Cache-Control"] = "private, max-age=600"
        return r

    @flask_app.route("/api/bets")
    @guard
    def api_bets(u):
        return _json(_run(_bets(u["id"])))

    @flask_app.route("/api/card")
    @guard
    def api_card(u):
        data, wait = _make_card(u["id"], u.get("first_name", "Player"))
        if data is None:
            return _json({"error": f"Please wait {wait // 60}m {wait % 60}s before making another card.", "wait": wait}, 429)
        r = Response(data, mimetype="image/jpeg")
        r.headers["Cache-Control"] = "no-store"
        return r

    @flask_app.route("/api/card/send", methods=["POST"])
    @guard
    def api_card_send(u):
        data, wait = _make_card(u["id"], u.get("first_name", "Player"))
        if data is None:
            return _json({"error": f"Please wait {wait // 60}m {wait % 60}s before making another card."}, 429)
        ok = _send_photo(u["id"], data, "🏏 Your CL Bot player card")
        return _json({"ok": ok} if ok else {"error": "Could not send. Start the bot in private chat first."}, 200 if ok else 400)

    try:
        import ludo, miniapp as _self
        ludo.register(flask_app, guard, _self)
    except Exception as e:
        print(f"ludo init error: {e}")
    try:
        import uno, miniapp as _self2
        uno.register(flask_app, guard, _self2)
    except Exception as e:
        print(f"uno init error: {e}")
    try:
        import cm_web, miniapp as _self3
        cm_web.register(flask_app, guard, _self3)
    except Exception as e:
        print(f"cricket manager web init error: {e}")

def make_app_command():
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
    async def app_cmd(update, context):
        base = os.environ.get("RENDER_EXTERNAL_URL") or "https://fantasy-bot-2-z3ch.onrender.com"
        url = base.rstrip("/") + "/app"
        if update.effective_chat.type == "private":
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("🏏 Open CL App", web_app=WebAppInfo(url=url))]])
            await update.message.reply_text("📱 Your CL Bot app — spin, claim, bank, stats, card and leaderboards.", reply_markup=kb)
        else:
            me = await context.bot.get_me()
            link = os.environ.get("MINIAPP_LINK") or f"https://t.me/{me.username}?startapp=cl"
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("🏏 Open CL App", url=link)]])
            await update.message.reply_text("📱 Your CL Bot app — spin, claim, bank, stats, card and leaderboards.", reply_markup=kb)
    return app_cmd
