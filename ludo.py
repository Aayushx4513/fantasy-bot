import asyncio, os, random, secrets, threading, time
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
_HERE = os.path.dirname(os.path.abspath(__file__))

COLORS = ["red", "green", "yellow", "blue"]
START = [0, 13, 26, 39]
SAFE = {0, 8, 13, 21, 26, 34, 39, 47}
FIN = 56
TURN_SECS = 30
LOBBY_TTL = 900
DONE_TTL = 600
GAME_TTL = 3 * 3600
REWARD = 2000
DAILY_LIMIT = 3
MAX_MISSED = 3
PREF = [0, 2, 1, 3]

_games = {}
_user_game = {}
_lock = threading.RLock()
_ALPHA = "abcdefghjkmnpqrstuvwxyz23456789"


# ---------------- engine ----------------
def _new_id():
    while True:
        i = "".join(secrets.choice(_ALPHA) for _ in range(5))
        if i not in _games:
            return i

def _player(uid, name, color):
    return {"uid": uid, "name": name, "color": color, "tokens": [-1, -1, -1, -1], "missed": 0}

def _free_color(g):
    used = {p["color"] for p in g["players"]}
    for c in PREF:
        if c not in used:
            return c
    return None

def _by_uid(g, uid):
    for p in g["players"]:
        if p["uid"] == uid:
            return p
    return None

def _forget(g):
    for p in g["players"]:
        if _user_game.get(p["uid"]) == g["id"]:
            _user_game.pop(p["uid"], None)

def _log(g, text):
    g["log"].append(text)
    del g["log"][:-6]

def create(uid, name, now=None):
    now = now or time.time()
    with _lock:
        gid = _user_game.get(uid)
        if gid and gid in _games and _games[gid]["status"] in ("lobby", "playing"):
            return _games[gid], False
        g = {"id": _new_id(), "status": "lobby", "host": uid, "players": [], "created": now, "touched": now,
             "turn": None, "phase": None, "dice": None, "legal": [], "deadline": None, "sixes": 0,
             "winner": None, "walkover": False, "reward": None, "reward_state": None, "log": [],
             "last_roll": None, "seq": 0, "done_at": None}
        g["players"].append(_player(uid, name, PREF[0]))
        _games[g["id"]] = g
        _user_game[uid] = g["id"]
        return g, True

def join(g, uid, name):
    if g["status"] != "lobby":
        return "Game already started."
    if _by_uid(g, uid):
        return None
    other = _user_game.get(uid)
    if other and other != g["id"] and other in _games and _games[other]["status"] in ("lobby", "playing"):
        return "You are already in another Ludo game."
    if len(g["players"]) >= 4:
        return "Lobby is full (4/4)."
    g["players"].append(_player(uid, name, _free_color(g)))
    _user_game[uid] = g["id"]
    g["touched"] = time.time()
    return None

def set_color(g, uid, c):
    p = _by_uid(g, uid)
    if g["status"] != "lobby" or not p:
        return "Not allowed."
    if c not in (0, 1, 2, 3):
        return "Bad colour."
    if any(q["color"] == c and q is not p for q in g["players"]):
        return "That colour is taken."
    p["color"] = c
    return None

def start(g, uid, now=None):
    now = now or time.time()
    if g["status"] != "lobby":
        return "Already started."
    if uid != g["host"]:
        return "Only the host can start."
    if len(g["players"]) < 2:
        return "Need at least 2 players."
    g["players"].sort(key=lambda p: p["color"])
    g["status"] = "playing"
    g["turn"] = g["players"][0]["uid"]
    g["phase"] = "roll"
    g["deadline"] = now + TURN_SECS
    g["touched"] = now
    _log(g, "Game started!")
    return None

def legal_moves(p, d):
    return [t for t, r in enumerate(p["tokens"]) if (r == -1 and d == 6) or (r >= 0 and r + d <= FIN)]

def _cur(g):
    return _by_uid(g, g["turn"])

def _next_turn(g, now):
    ps = g["players"]
    i = next((k for k, p in enumerate(ps) if p["uid"] == g["turn"]), -1)
    g["turn"] = ps[(i + 1) % len(ps)]["uid"]
    g["phase"] = "roll"
    g["dice"] = None
    g["legal"] = []
    g["sixes"] = 0
    g["deadline"] = now + TURN_SECS

def _finish(g, uid, now, walkover=False):
    g["status"] = "done"
    g["winner"] = uid
    g["walkover"] = walkover
    g["phase"] = None
    g["deadline"] = None
    g["done_at"] = now
    g["reward_state"] = None if walkover else "pending"
    _forget(g)

def do_roll(g, now=None, d=None):
    now = now or time.time()
    p = _cur(g)
    d = d or random.randint(1, 6)
    g["seq"] += 1
    g["last_roll"] = {"uid": p["uid"], "dice": d, "seq": g["seq"]}
    g["dice"] = d
    if d == 6:
        g["sixes"] += 1
        if g["sixes"] >= 3:
            _log(g, f"{p['name']} rolled three 6s in a row - turn lost!")
            _next_turn(g, now)
            return
    leg = legal_moves(p, d)
    if not leg:
        _log(g, f"{p['name']} rolled {d} - no move.")
        _next_turn(g, now)
        return
    g["legal"] = leg
    g["phase"] = "move"
    g["deadline"] = now + TURN_SECS
    if len({p["tokens"][t] for t in leg}) == 1:
        do_move(g, leg[0], now)

def do_move(g, t, now=None):
    now = now or time.time()
    p = _cur(g)
    d = g["dice"]
    r = p["tokens"][t]
    nr = 0 if r == -1 else r + d
    p["tokens"][t] = nr
    captured = False
    if 0 <= nr <= 50:
        cell = (START[p["color"]] + nr) % 52
        if cell not in SAFE:
            for o in g["players"]:
                if o is p:
                    continue
                for i, tr in enumerate(o["tokens"]):
                    if 0 <= tr <= 50 and (START[o["color"]] + tr) % 52 == cell:
                        o["tokens"][i] = -1
                        captured = True
                        _log(g, f"{p['name']} captured a token of {o['name']}!")
    if nr == FIN:
        _log(g, f"{p['name']} brought a token home!")
    if all(x == FIN for x in p["tokens"]):
        _log(g, f"{p['name']} wins!")
        _finish(g, p["uid"], now)
        return
    p["missed"] = 0 if g.get("_manual") else p["missed"]
    extra = d == 6 or captured or nr == FIN
    if d != 6:
        g["sixes"] = 0
    g["legal"] = []
    g["dice"] = None
    if extra:
        g["phase"] = "roll"
        g["deadline"] = now + TURN_SECS
    else:
        _next_turn(g, now)

def _auto_pick(g):
    p = _cur(g)
    d = g["dice"]
    best, score = g["legal"][0], -1
    for t in g["legal"]:
        r = p["tokens"][t]
        nr = 0 if r == -1 else r + d
        s = r
        if nr == FIN:
            s += 100
        if r == -1:
            s += 40
        if 0 <= nr <= 50:
            cell = (START[p["color"]] + nr) % 52
            if cell not in SAFE and any(0 <= tr <= 50 and (START[o["color"]] + tr) % 52 == cell
                                        for o in g["players"] if o is not p for tr in o["tokens"]):
                s += 60
        if s > score:
            best, score = t, s
    return best

def remove_player(g, uid, now=None):
    now = now or time.time()
    p = _by_uid(g, uid)
    if not p:
        return
    if g["status"] == "lobby":
        g["players"].remove(p)
        _user_game.pop(uid, None)
        if not g["players"]:
            _games.pop(g["id"], None)
        elif g["host"] == uid:
            g["host"] = g["players"][0]["uid"]
        return
    if g["status"] != "playing":
        return
    was_turn = g["turn"] == uid
    ps = g["players"]
    i = ps.index(p)
    nxt = ps[(i + 1) % len(ps)]["uid"] if len(ps) > 1 else None
    ps.remove(p)
    _user_game.pop(uid, None)
    _log(g, f"{p['name']} left the game.")
    if len(ps) == 1:
        _finish(g, ps[0]["uid"], now, walkover=True)
        return
    if was_turn:
        g["turn"] = nxt
        g["phase"] = "roll"
        g["dice"] = None
        g["legal"] = []
        g["sixes"] = 0
        g["deadline"] = now + TURN_SECS

def tick(g, now=None):
    """Lazy housekeeping + auto-play of overdue turns. Returns False if the game was deleted."""
    now = now or time.time()
    if g["status"] == "lobby" and now - g["touched"] > LOBBY_TTL:
        _forget(g)
        _games.pop(g["id"], None)
        return False
    if g["status"] == "done" and g["done_at"] and now - g["done_at"] > DONE_TTL:
        _games.pop(g["id"], None)
        return False
    if now - g["created"] > GAME_TTL:
        _forget(g)
        _games.pop(g["id"], None)
        return False
    if g["status"] == "playing" and g["deadline"] and now > g["deadline"]:
        p = _cur(g)
        p["missed"] += 1
        if p["missed"] >= MAX_MISSED:
            remove_player(g, p["uid"], now)
            return True
        _log(g, f"{p['name']} ran out of time - auto move.")
        g["_manual"] = False
        if g["phase"] == "roll":
            do_roll(g, now)
        if g["status"] == "playing" and g["phase"] == "move" and g["turn"] == p["uid"]:
            do_move(g, _auto_pick(g), now)
    return True

def act_roll(g, uid, now=None):
    if g["status"] != "playing" or g["turn"] != uid or g["phase"] != "roll":
        return "Not your turn."
    _cur(g)["missed"] = 0
    g["_manual"] = True
    do_roll(g, now)
    return None

def act_move(g, uid, t, now=None):
    if g["status"] != "playing" or g["turn"] != uid or g["phase"] != "move":
        return "Not your turn."
    if t not in g["legal"]:
        return "That token cannot move."
    _cur(g)["missed"] = 0
    g["_manual"] = True
    do_move(g, t, now)
    return None

def view(g, uid, now=None):
    now = now or time.time()
    me = _by_uid(g, uid)
    your_turn = bool(me) and g["status"] == "playing" and g["turn"] == uid
    return {
        "id": g["id"], "status": g["status"], "host": g["host"], "now": now,
        "players": [{"uid": p["uid"], "name": p["name"], "color": p["color"], "tokens": list(p["tokens"]),
                     "missed": p["missed"], "home": sum(1 for x in p["tokens"] if x == FIN)} for p in g["players"]],
        "turn": g["turn"], "phase": g["phase"], "dice": g["dice"], "last_roll": g["last_roll"],
        "legal": list(g["legal"]) if your_turn and g["phase"] == "move" else [],
        "deadline": g["deadline"], "winner": g["winner"], "walkover": g["walkover"],
        "reward": g["reward"], "log": g["log"][-4:], "you": uid if me else None,
        "reward_amount": REWARD, "limit": DAILY_LIMIT,
    }


# ---------------- reward ----------------
async def _pay(M, uid):
    day = datetime.now(IST).date().isoformat()

    async def fn(c):
        row = await c.fetchrow("SELECT wins FROM ludo_reward WHERE user_id = $1 AND day = $2", uid, day)
        n = int(row["wins"]) if row else 0
        if n >= DAILY_LIMIT:
            return {"paid": False, "reason": f"Daily limit reached ({DAILY_LIMIT} rewarded wins per day)."}
        await c.execute("DELETE FROM ludo_reward WHERE user_id = $1 AND day = $2", uid, day)
        await c.execute("INSERT INTO ludo_reward (user_id, day, wins) VALUES ($1, $2, $3)", uid, day, n + 1)
        await c.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", REWARD, uid)
        bal = await c.fetchval("SELECT balance FROM users WHERE user_id = $1", uid)
        return {"paid": True, "amount": REWARD, "balance": int(bal), "left": DAILY_LIMIT - n - 1}
    return await M._tx(uid, fn)


# ---------------- routes ----------------
def register(flask_app, guard, M):
    from flask import request, Response
    try:
        M._run(M._run_sql("CREATE TABLE IF NOT EXISTS ludo_reward (user_id BIGINT, day TEXT, wins INT, PRIMARY KEY (user_id, day))"))
    except Exception as e:
        print(f"ludo init error: {e}")

    def name_of(u):
        n = M._run(M._fetchval("SELECT name FROM users WHERE user_id = $1", u["id"]))
        return n, (n or u.get("first_name") or "Player")

    def settle(g):
        with _lock:
            if g["reward_state"] != "pending":
                return
            g["reward_state"] = "paying"
            uid = g["winner"]
        try:
            res = M._run(_pay(M, uid))
        except Exception as e:
            print(f"ludo reward error: {e}")
            res = {"paid": False, "reason": "Could not pay the reward. Contact an admin."}
        with _lock:
            g["reward"] = res
            g["reward_state"] = "done"

    def reply(g, uid, err=None):
        if g is not None:
            settle(g)
        with _lock:
            body = {"game": view(g, uid) if g is not None else None}
        if err:
            body["error"] = err
            return M._json(body, 400)
        return M._json(body)

    def get_game(gid):
        g = _games.get(gid)
        if g and not tick(g):
            return None
        return g

    @flask_app.route("/ludo")
    def ludo_page():
        with open(os.path.join(_HERE, "ludo_ui.html"), encoding="utf-8") as f:
            r = Response(f.read(), mimetype="text/html")
        r.headers["Cache-Control"] = "no-store"
        return r

    @flask_app.route("/api/ludo/state")
    @guard
    def ludo_state(u):
        gid = (request.args.get("g") or "").strip().lower()
        with _lock:
            if not gid:
                gid = _user_game.get(u["id"])
            g = get_game(gid) if gid else None
        return reply(g, u["id"])

    @flask_app.route("/api/ludo/create", methods=["POST"])
    @guard
    def ludo_create(u):
        n, name = name_of(u)
        if n is None:
            return M._json({"error": "Send /start to the bot first."}, 400)
        with _lock:
            g, _ = create(u["id"], name)
        return reply(g, u["id"])

    def simple(path, fn_name, op):
        def view_fn(u):
            if M._too_fast(u["id"], "ludo_" + fn_name, 0.25):
                return M._json({"error": "Too fast."}, 429)
            body = request.get_json(silent=True) or {}
            gid = str(body.get("g") or "").strip().lower()
            if fn_name == "join":
                n, name = name_of(u)
                if n is None:
                    return M._json({"error": "Send /start to the bot first."}, 400)
            else:
                name = None
            with _lock:
                g = get_game(gid)
                if g is None:
                    return M._json({"game": None, "error": "Game not found or expired."}, 404)
                err = op(g, u["id"], name, body)
            return reply(g, u["id"], err)
        view_fn.__name__ = "ludo_" + fn_name
        flask_app.route("/api/ludo/" + path, methods=["POST"])(guard(view_fn))

    def _int(x, d=-1):
        try:
            return int(x)
        except Exception:
            return d

    def op_leave(g, uid, name, body):
        if _by_uid(g, uid):
            remove_player(g, uid)
        return None

    simple("join", "join", lambda g, uid, name, b: join(g, uid, name))
    simple("leave", "leave", op_leave)
    simple("start", "start", lambda g, uid, name, b: start(g, uid))
    simple("color", "color", lambda g, uid, name, b: set_color(g, uid, _int(b.get("c"))))
    simple("roll", "roll", lambda g, uid, name, b: act_roll(g, uid))
    simple("move", "move", lambda g, uid, name, b: act_move(g, uid, _int(b.get("t"))))


def make_ludo_command():
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

    async def ludo_cmd(update, context):
        import miniapp as M
        u = update.effective_user
        loop = asyncio.get_running_loop()
        name = await loop.run_in_executor(None, lambda: M._run(M._fetchval("SELECT name FROM users WHERE user_id = $1", u.id)))
        if name is None:
            await update.message.reply_text("❌ Send /start first!")
            return
        with _lock:
            g, created = create(u.id, name or u.first_name or "Player")
            gid = g["id"]
            n = len(g["players"])
            status = g["status"]
        base = (os.environ.get("RENDER_EXTERNAL_URL") or "https://fantasy-bot-2-z3ch.onrender.com").rstrip("/")
        if update.effective_chat.type == "private":
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("🎲 Open Ludo", web_app=WebAppInfo(url=f"{base}/ludo?g={gid}"))]])
        else:
            me = await context.bot.get_me()
            link = (os.environ.get("MINIAPP_LINK") or f"https://t.me/{me.username}").rstrip("/")
            sep = "&" if "?" in link else "?"
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("🎲 Open Ludo", url=f"{link}{sep}startapp=ludo_{gid}")]])
        head = "🎲 Ludo lobby created!" if created else ("🎲 You are already in a Ludo game." if status == "lobby" else "🎲 Your Ludo game is running.")
        await update.message.reply_text(
            f"{head}\nHost: {name}\nPlayers: {n}/4 (2 to 4)\nGame code: {gid}\n\n"
            f"🏆 Winner gets {REWARD:,} credits ({DAILY_LIMIT} rewarded wins per day).\n"
            f"Tap the button, join and wait for the host to press Start.", reply_markup=kb)
    return ludo_cmd
