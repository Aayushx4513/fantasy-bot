import asyncio, os, random, secrets, threading, time
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
_HERE = os.path.dirname(os.path.abspath(__file__))

MIN_P, MAX_P = 2, 10
TURN_SECS = 30
LOBBY_TTL = 900
DONE_TTL = 600
GAME_TTL = 3 * 3600
REWARD = 2000
DAILY_LIMIT = 3
MAX_MISSED = 3
MIN_REWARD_PLAYERS = 2
COLORS = "RYGB"
CNAME = {"R": "Red", "Y": "Yellow", "G": "Green", "B": "Blue"}

_games = {}
_user_game = {}
_lock = threading.RLock()
_ALPHA = "abcdefghjkmnpqrstuvwxyz23456789"


# ---------------- cards ----------------
# card = 2 chars: colour (R Y G B or W) + value (0-9, S skip, X reverse, D draw2, W wild, F wild+4)
def make_deck():
    d = []
    for c in COLORS:
        d.append(c + "0")
        for v in "123456789SXD":
            d += [c + v, c + v]
    d += ["WW"] * 4 + ["WF"] * 4
    return d

def playable(card, top, color):
    return card[0] == "W" or card[0] == color or card[1] == top[1]

def _new_id():
    while True:
        i = "".join(secrets.choice(_ALPHA) for _ in range(5))
        if i not in _games:
            return i

def _player(uid, name):
    return {"uid": uid, "name": name, "hand": [], "missed": 0}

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

def _idx(g):
    return next(k for k, p in enumerate(g["players"]) if p["uid"] == g["turn"])

def _draw_cards(g, p, n):
    for _ in range(n):
        if not g["deck"]:
            if len(g["discard"]) <= 1:
                return
            top = g["discard"].pop()
            g["deck"] = g["discard"]
            g["discard"] = [top]
            random.shuffle(g["deck"])
        p["hand"].append(g["deck"].pop())


# ---------------- lobby ----------------
def create(uid, name, now=None):
    now = now or time.time()
    with _lock:
        gid = _user_game.get(uid)
        if gid and gid in _games and _games[gid]["status"] in ("lobby", "playing"):
            return _games[gid], False
        g = {"id": _new_id(), "status": "lobby", "host": uid, "players": [_player(uid, name)], "created": now, "touched": now,
             "deck": [], "discard": [], "color": None, "dir": 1, "turn": None, "phase": None, "drawn": None,
             "deadline": None, "winner": None, "walkover": False, "reward": None, "reward_state": None,
             "log": [], "start_n": 0, "done_at": None}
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
        return "You are already in another UNO game."
    if len(g["players"]) >= MAX_P:
        return f"Lobby is full ({MAX_P}/{MAX_P})."
    g["players"].append(_player(uid, name))
    _user_game[uid] = g["id"]
    g["touched"] = time.time()
    return None

def start(g, uid, now=None):
    now = now or time.time()
    if g["status"] != "lobby":
        return "Already started."
    if uid != g["host"]:
        return "Only the host can start."
    if len(g["players"]) < MIN_P:
        return "Need at least 2 players."
    deck = make_deck()
    random.shuffle(deck)
    g["deck"] = deck
    for p in g["players"]:
        p["hand"] = [g["deck"].pop() for _ in range(7)]
    random.shuffle(g["players"])
    k = next(i for i, c in enumerate(g["deck"]) if c[1] in "0123456789")
    first = g["deck"].pop(k)
    g["discard"] = [first]
    g["color"] = first[0]
    g["dir"] = 1
    g["turn"] = g["players"][0]["uid"]
    g["phase"] = "play"
    g["drawn"] = None
    g["deadline"] = now + TURN_SECS
    g["status"] = "playing"
    g["start_n"] = len(g["players"])
    g["touched"] = now
    _log(g, "Game started!")
    return None


# ---------------- engine ----------------
def _advance(g, now, steps=1):
    ps = g["players"]
    i = _idx(g)
    g["turn"] = ps[(i + g["dir"] * steps) % len(ps)]["uid"]
    g["phase"] = "play"
    g["drawn"] = None
    g["deadline"] = now + TURN_SECS

def _finish(g, uid, now, walkover=False):
    g["status"] = "done"
    g["winner"] = uid
    g["walkover"] = walkover
    g["phase"] = None
    g["deadline"] = None
    g["done_at"] = now
    g["reward_state"] = None if (walkover or g["start_n"] < MIN_REWARD_PLAYERS) else "pending"
    _forget(g)

def do_play(g, i, color, now):
    p = _by_uid(g, g["turn"])
    card = p["hand"].pop(i)
    g["discard"].append(card)
    g["color"] = color if card[0] == "W" else card[0]
    name = p["name"]
    names = {"S": "Skip", "X": "Reverse", "D": "Draw 2", "W": "Wild", "F": "Wild Draw 4"}
    label = names.get(card[1], card[1])
    if card[0] == "W":
        _log(g, f"{name} played {label} -> {CNAME[g['color']]}")
    else:
        _log(g, f"{name} played {label}")
    if len(p["hand"]) == 1:
        _log(g, f"{name}: UNO!")
    if not p["hand"]:
        _log(g, f"{name} wins!")
        _finish(g, p["uid"], now)
        return
    n = len(g["players"])
    v = card[1]
    if v == "S":
        _advance(g, now, 2)
    elif v == "X":
        g["dir"] *= -1
        _advance(g, now, 2 if n == 2 else 1)
    elif v in "DF":
        _advance(g, now, 1)
        victim = _by_uid(g, g["turn"])
        k = 2 if v == "D" else 4
        _draw_cards(g, victim, k)
        _log(g, f"{victim['name']} draws {k} and loses the turn")
        _advance(g, now, 1)
    else:
        _advance(g, now, 1)

def act_play(g, uid, i, color="", now=None):
    now = now or time.time()
    if g["status"] != "playing" or g["turn"] != uid:
        return "Not your turn."
    p = _by_uid(g, uid)
    if not isinstance(i, int) or not (0 <= i < len(p["hand"])):
        return "Bad card."
    if g["phase"] == "drawn" and i != g["drawn"]:
        return "You can only play the card you just drew, or pass."
    card = p["hand"][i]
    if not playable(card, g["discard"][-1], g["color"]):
        return "That card cannot be played now."
    if card[0] == "W" and (len(color) != 1 or color not in COLORS):
        return "Choose a colour."
    p["missed"] = 0
    do_play(g, i, color, now)
    return None

def act_draw(g, uid, now=None):
    now = now or time.time()
    if g["status"] != "playing" or g["turn"] != uid or g["phase"] != "play":
        return "Not your turn."
    p = _by_uid(g, uid)
    p["missed"] = 0
    before = len(p["hand"])
    _draw_cards(g, p, 1)
    if len(p["hand"]) == before:
        _log(g, f"{p['name']} cannot draw - no cards left.")
        _advance(g, now, 1)
        return None
    c = p["hand"][-1]
    if playable(c, g["discard"][-1], g["color"]):
        g["phase"] = "drawn"
        g["drawn"] = len(p["hand"]) - 1
        g["deadline"] = now + TURN_SECS
        _log(g, f"{p['name']} drew a card")
    else:
        _log(g, f"{p['name']} drew a card and passed")
        _advance(g, now, 1)
    return None

def act_pass(g, uid, now=None):
    now = now or time.time()
    if g["status"] != "playing" or g["turn"] != uid or g["phase"] != "drawn":
        return "You can only pass after drawing."
    _by_uid(g, uid)["missed"] = 0
    _advance(g, now, 1)
    return None

def _auto(g, now):
    p = _by_uid(g, g["turn"])
    top, col = g["discard"][-1], g["color"]
    if g["phase"] == "drawn":
        _auto_play(g, p, g["drawn"], now)
        return
    cand = [k for k, c in enumerate(p["hand"]) if playable(c, top, col)]
    if cand:
        cand.sort(key=lambda k: p["hand"][k][0] == "W")
        _auto_play(g, p, cand[0], now)
        return
    act_draw(g, p["uid"], now)
    if g["status"] == "playing" and g["turn"] == p["uid"] and g["phase"] == "drawn":
        _auto_play(g, p, g["drawn"], now)

def _auto_play(g, p, i, now):
    c = p["hand"][i]
    color = None
    if c[0] == "W":
        cnt = {x: 0 for x in COLORS}
        for h in p["hand"]:
            if h[0] in cnt:
                cnt[h[0]] += 1
        color = max(cnt, key=cnt.get)
    do_play(g, i, color, now)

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
    step = 1 if g["dir"] == 1 else -1
    nxt = ps[(i + step) % len(ps)]["uid"] if len(ps) > 1 else None
    g["deck"] = p["hand"] + g["deck"]
    ps.remove(p)
    _user_game.pop(uid, None)
    _log(g, f"{p['name']} left the game.")
    if len(ps) == 1:
        _finish(g, ps[0]["uid"], now, walkover=True)
        return
    if was_turn:
        g["turn"] = nxt
        g["phase"] = "play"
        g["drawn"] = None
        g["deadline"] = now + TURN_SECS

def tick(g, now=None):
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
        p = _by_uid(g, g["turn"])
        p["missed"] += 1
        if p["missed"] >= MAX_MISSED:
            remove_player(g, p["uid"], now)
            return True
        _log(g, f"{p['name']} ran out of time - auto move.")
        _auto(g, now)
    return True

def view(g, uid, now=None):
    now = now or time.time()
    me = _by_uid(g, uid)
    top = g["discard"][-1] if g["discard"] else None
    hand = []
    if me:
        for k, c in enumerate(me["hand"]):
            ok = g["status"] == "playing" and g["turn"] == uid and playable(c, top, g["color"]) and (g["phase"] != "drawn" or k == g["drawn"])
            hand.append({"c": c, "ok": bool(ok)})
    return {
        "id": g["id"], "status": g["status"], "host": g["host"], "now": now, "max": MAX_P,
        "players": [{"uid": p["uid"], "name": p["name"], "count": len(p["hand"]), "missed": p["missed"]} for p in g["players"]],
        "hand": hand, "top": top, "color": g["color"], "dir": g["dir"], "turn": g["turn"], "phase": g["phase"],
        "drawn": g["drawn"] if me and g["turn"] == uid else None, "pile": len(g["deck"]),
        "deadline": g["deadline"], "winner": g["winner"], "walkover": g["walkover"], "reward": g["reward"],
        "log": g["log"][-4:], "you": uid if me else None, "reward_amount": REWARD, "limit": DAILY_LIMIT,
        "reward_possible": g["start_n"] >= MIN_REWARD_PLAYERS,
    }


# ---------------- reward ----------------
async def _pay(M, uid):
    day = datetime.now(IST).date().isoformat()

    async def fn(c):
        row = await c.fetchrow("SELECT wins FROM uno_reward WHERE user_id = $1 AND day = $2", uid, day)
        n = int(row["wins"]) if row else 0
        if n >= DAILY_LIMIT:
            return {"paid": False, "reason": f"Daily limit reached ({DAILY_LIMIT} rewarded wins per day)."}
        await c.execute("DELETE FROM uno_reward WHERE user_id = $1 AND day = $2", uid, day)
        await c.execute("INSERT INTO uno_reward (user_id, day, wins) VALUES ($1, $2, $3)", uid, day, n + 1)
        await c.execute("UPDATE users SET balance = balance + $1 WHERE user_id = $2", REWARD, uid)
        bal = await c.fetchval("SELECT balance FROM users WHERE user_id = $1", uid)
        return {"paid": True, "amount": REWARD, "balance": int(bal), "left": DAILY_LIMIT - n - 1}
    return await M._tx(uid, fn)


# ---------------- routes ----------------
def register(flask_app, guard, M):
    from flask import request, Response
    try:
        M._run(M._run_sql("CREATE TABLE IF NOT EXISTS uno_reward (user_id BIGINT, day TEXT, wins INT, PRIMARY KEY (user_id, day))"))
    except Exception as e:
        print(f"uno init error: {e}")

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
            print(f"uno reward error: {e}")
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

    @flask_app.route("/uno")
    def uno_page():
        with open(os.path.join(_HERE, "uno_ui.html"), encoding="utf-8") as f:
            r = Response(f.read(), mimetype="text/html")
        r.headers["Cache-Control"] = "no-store"
        return r

    @flask_app.route("/api/uno/state")
    @guard
    def uno_state(u):
        gid = (request.args.get("g") or "").strip().lower()
        with _lock:
            if not gid:
                gid = _user_game.get(u["id"])
            g = get_game(gid) if gid else None
        return reply(g, u["id"])

    @flask_app.route("/api/uno/create", methods=["POST"])
    @guard
    def uno_create(u):
        n, name = name_of(u)
        if n is None:
            return M._json({"error": "Send /start to the bot first."}, 400)
        with _lock:
            g, _ = create(u["id"], name)
        return reply(g, u["id"])

    def simple(path, op):
        def view_fn(u):
            if M._too_fast(u["id"], "uno_" + path, 0.25):
                return M._json({"error": "Too fast."}, 429)
            body = request.get_json(silent=True) or {}
            gid = str(body.get("g") or "").strip().lower()
            name = None
            if path == "join":
                n, name = name_of(u)
                if n is None:
                    return M._json({"error": "Send /start to the bot first."}, 400)
            with _lock:
                g = get_game(gid)
                if g is None:
                    return M._json({"game": None, "error": "Game not found or expired."}, 404)
                err = op(g, u["id"], name, body)
            return reply(g, u["id"], err)
        view_fn.__name__ = "uno_" + path
        flask_app.route("/api/uno/" + path, methods=["POST"])(guard(view_fn))

    def _int(x, d=-1):
        try:
            return int(x)
        except Exception:
            return d

    def op_leave(g, uid, name, body):
        if _by_uid(g, uid):
            remove_player(g, uid)
        return None

    simple("join", lambda g, uid, name, b: join(g, uid, name))
    simple("leave", op_leave)
    simple("start", lambda g, uid, name, b: start(g, uid))
    simple("play", lambda g, uid, name, b: act_play(g, uid, _int(b.get("i")), str(b.get("c") or "")))
    simple("draw", lambda g, uid, name, b: act_draw(g, uid))
    simple("pass", lambda g, uid, name, b: act_pass(g, uid))


def make_uno_command():
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

    async def uno_cmd(update, context):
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
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("🃏 Open UNO", web_app=WebAppInfo(url=f"{base}/uno?g={gid}"))]])
        else:
            me = await context.bot.get_me()
            link = (os.environ.get("MINIAPP_LINK") or f"https://t.me/{me.username}").rstrip("/")
            sep = "&" if "?" in link else "?"
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("🃏 Open UNO", url=f"{link}{sep}startapp=uno_{gid}")]])
        head = "🃏 UNO lobby created!" if created else ("🃏 You are already in an UNO game." if status == "lobby" else "🃏 Your UNO game is running.")
        await update.message.reply_text(
            f"{head}\nHost: {name}\nPlayers: {n}/{MAX_P} (2 to {MAX_P})\nGame code: {gid}\n\n"
            f"🏆 Winner gets {REWARD:,} credits ({DAILY_LIMIT} rewarded wins per day).\n"
            f"Tap the button, join and wait for the host to press Start.", reply_markup=kb)
    return uno_cmd
