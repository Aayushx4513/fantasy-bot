import asyncio, html, json, os, random, time
from collections import Counter
from pvp_sim import play, overs_s, fkey

CMDS = {"pvp_ipl": "IPL", "pvp_t20i": "T20I", "pvp_odi": "ODI", "pvp_test": "TEST"}
BUDGET, SLOTS, MAXSKIP, MAX_RAISES, MINP = 110, 11, 2, 3, 2
TURN_S, COUNTER_S, INVITE_S = 30, 10, 60
games, user_game = {}, {}
_DATA = {}

def pool_for(fmt):
    if not _DATA:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pvp_players.json")
        try: _DATA.update(json.load(open(p, encoding="utf-8")))
        except Exception: pass
    return [dict(x) for x in _DATA.get(fmt, [])]

def esc(s): return html.escape(str(s))
def mention(p): return f'<a href="tg://user?id={p["uid"]}">{esc(p["name"])}</a>'

# ---------------- engine ----------------
def new_game(chat, fmt, host, target=None):
    pl = lambda u: dict(uid=u.id, name=(u.first_name or "Player")[:20], budget=BUDGET, skips=0, team=[], paid=[])
    g = dict(chat=chat, fmt=fmt, phase="invite", ps=[pl(host)], target=target.id if target else None,
             tname=(target.first_name if target else None), pool=[], idx=0, skipped=[], turn=0, nom=0, card=None,
             price=0, holder=0, raises=0, ver=0, log=[], msg=None, result=None, t0=time.time(), lock=asyncio.Lock())
    return g

def pl_legal(g, pl, card, price, strict=True):
    if len(pl["team"]) >= SLOTS: return False
    left = SLOTS - len(pl["team"]) - 1
    if price > pl["budget"] - left * MINP: return False
    if not strict: return True
    t = pl["team"] + [card]; c = Counter(p["r"] for p in t)
    nwk = max(0, 1 - c["WK"]); nbowl = max(0, 4 - c["BOWL"] - c["AR"]); nbat = max(0, 3 - c["BAT"] - c["WK"] - nwk)
    if nwk + nbowl + nbat > left: return False
    if g["fmt"] == "IPL" and sum(p["os"] for p in t) > 4: return False
    return True

def start_draft(g):
    g["pool"] = pool_for(g["fmt"]); random.shuffle(g["pool"])
    g["phase"] = "nom"; g["turn"] = g["nom"] = random.randint(0, 1)
    g["log"].append(f"🎲 {esc(g['ps'][g['turn']]['name'])} nominates first")
    advance(g)

def draw(g, pl):
    for attempt in (0, 1, 2):
        strict = attempt < 2
        while g["idx"] < len(g["pool"]):
            c = g["pool"][g["idx"]]; g["idx"] += 1
            if pl_legal(g, pl, c, c["p"], strict): return c
        own = {x["id"] for p in g["ps"] for x in p["team"]}
        g["pool"] = [x for x in pool_for(g["fmt"]) if x["id"] not in own]
        random.shuffle(g["pool"]); g["skipped"] = []; g["idx"] = 0
    return None

def buy(g, i, card, price):
    pl = g["ps"][i]; pl["team"].append(card); pl["budget"] -= price; pl["paid"].append(price)

def advance(g):
    while True:
        if all(len(p["team"]) >= SLOTS for p in g["ps"]): return finish(g)
        if len(g["ps"][g["turn"]]["team"]) >= SLOTS: g["turn"] = 1 - g["turn"]
        pl = g["ps"][g["turn"]]; c = draw(g, pl)
        if c is None: return abort(g, "No valid players left in the pool.")
        g["card"] = c
        if pl["skips"] >= MAXSKIP:        # forced auto-buy at base price
            buy(g, g["turn"], c, c["p"])
            g["log"].append(f"🔒 {esc(pl['name'])} was forced to take <b>{esc(c['n'])}</b> for {c['p']} Cr")
            g["turn"] = 1 - g["turn"]; continue
        g["phase"] = "nom"; return

def can_raise(g, i, inc=1):
    return len(g["ps"][i]["team"]) < SLOTS and pl_legal(g, g["ps"][i], g["card"], g["price"] + inc)

def act_bid(g, uid):
    if g["phase"] != "nom" or g["ps"][g["turn"]]["uid"] != uid: return "Not your turn"
    c = g["card"]; g["phase"] = "cnt"; g["price"] = c["p"]; g["holder"] = g["turn"]; g["raises"] = 0
    if g["raises"] >= MAX_RAISES or not can_raise(g, 1 - g["turn"]): resolve(g)
    return None

def resolve(g):
    h = g["holder"]; c = g["card"]; buy(g, h, c, g["price"])
    g["log"].append(f"✅ {esc(g['ps'][h]['name'])} got <b>{esc(c['n'])}</b> for {g['price']} Cr")
    g["turn"] = 1 - g["nom"]; g["nom"] = g["turn"]; g["phase"] = "nom"; advance(g)

def act_raise(g, uid, inc):
    ch = 1 - g["holder"]
    if g["phase"] != "cnt" or g["ps"][ch]["uid"] != uid: return "Not your turn"
    if not can_raise(g, ch, inc): return "Can't afford / team rules"
    g["price"] += inc; g["holder"] = ch; g["raises"] += 1
    g["log"].append(f"⬆️ {esc(g['ps'][ch]['name'])} raised to {g['price']} Cr")
    if g["raises"] >= MAX_RAISES or not can_raise(g, 1 - ch): resolve(g)
    return None

def act_pass(g, uid):
    ch = 1 - g["holder"]
    if g["phase"] != "cnt" or g["ps"][ch]["uid"] != uid: return "Not your turn"
    resolve(g); return None

def act_skip(g, uid):
    if g["phase"] != "nom" or g["ps"][g["turn"]]["uid"] != uid: return "Not your turn"
    pl = g["ps"][g["turn"]]
    if pl["skips"] >= MAXSKIP: return "No skips left"
    pl["skips"] += 1; g["skipped"].append(g["card"])
    g["log"].append(f"⏭ {esc(pl['name'])} skipped {esc(g['card']['n'])} ({MAXSKIP - pl['skips']} skips left)")
    g["turn"] = 1 - g["turn"]; g["nom"] = g["turn"]; advance(g); return None

def timeout(g):
    if g["phase"] == "nom": act_skip(g, g["ps"][g["turn"]]["uid"])
    elif g["phase"] == "cnt": act_pass(g, g["ps"][1 - g["holder"]]["uid"])

def abort(g, why):
    g["phase"] = "done"; g["result"] = dict(abort=why)

def finish(g):
    g["phase"] = "sim"

def run_match(g):
    T = [g["ps"][0]["team"], g["ps"][1]["team"]]; fmt = g["fmt"]
    n = 40 if fkey(fmt) == "TEST" else 80; w = [0, 0]
    for _ in range(n):
        r = play(T[0], T[1], fmt)
        if r["winner"] is not None: w[r["winner"]] += 1
    m = play(T[0], T[1], fmt); tot = max(1, sum(w))
    m["prob"] = [round(100 * w[0] / tot), round(100 * w[1] / tot)]
    g["result"] = m; g["phase"] = "done"

# ---------------- rendering ----------------
ROLE = {"BAT": "🏏", "BOWL": "🎯", "AR": "⚡", "WK": "🧤"}
def line(g, i):
    p = g["ps"][i]; mark = ""
    if g["phase"] in ("nom", "cnt"): mark = "👉 " if (g["turn"] if g["phase"] == "nom" else 1 - g["holder"]) == i else ""
    return f'{"🔵" if i == 0 else "🔴"} {mark}{mention(p)} — <b>{p["budget"]} Cr</b> · {len(p["team"])}/{SLOTS} · skips {MAXSKIP - p["skips"]}'

def card_txt(c, fmt):
    os_ = " ✈️ OS" if c.get("os") else ""
    return f'{ROLE.get(c["r"], "")} <b>{esc(c["n"])}</b> · {c["r"]}{os_} · {esc(c["c"])}\nBat {c["bat"]} | Bowl {c["bowl"]} · Base <b>{c["p"]} Cr</b>'

def sheet(p):
    rows = sorted(zip(p["team"], p["paid"]), key=lambda x: -x[1])
    return "\n".join(f'{ROLE.get(c["r"], "")} {esc(c["n"])} · {pr} Cr' for c, pr in rows)

def scoreline(g, m):
    names = [esc(g["ps"][i]["name"]) for i in (0, 1)]; out = []
    if m["test"]:
        tot = [[], []]
        for t, inn in zip(m["order"], m["inns"]): tot[t].append(f'{inn["runs"]}' + ("" if inn["all_out"] else f'/{inn["wkts"]}'))
        for i in (0, 1): out.append(f'{"🔵" if i == 0 else "🔴"} {names[i]}: ' + " & ".join(tot[i]))
    else:
        for t, inn in zip(m["order"], m["inns"]):
            out.append(f'{"🔵" if t == 0 else "🔴"} {names[t]}: <b>{inn["runs"]}/{inn["wkts"]}</b> ({overs_s(inn["balls"])} ov)')
    return "\n".join(out)

def stars(g, m):
    best_bat, best_bowl = None, None
    for t, inn in zip(m["order"], m["inns"]):
        team = g["ps"][t]["team"]; opp = g["ps"][1 - t]["team"]
        for p in team:
            r, b, _ = inn["bat"].get(p["id"], (0, 0, ""))
            if best_bat is None or r > best_bat[0]: best_bat = (r, b, p["n"])
        for p in opp:
            r, w, b = inn["bowl"].get(p["id"], (0, 0, 0))
            k = (w, -r)
            if b and (best_bowl is None or k > best_bowl[0]): best_bowl = (k, r, w, p["n"])
    s = []
    if best_bat: s.append(f"🏏 Top score: {esc(best_bat[2])} {best_bat[0]} ({best_bat[1]})")
    if best_bowl: s.append(f"🎯 Best bowling: {esc(best_bowl[3])} {best_bowl[2]}/{best_bowl[1]}")
    return "\n".join(s)

def render(g):
    from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as M
    c = g["chat"]; fmt = g["fmt"]; head = f"🏏 <b>PVP DRAFT · {fmt}</b>"
    if g["phase"] == "invite":
        h = g["ps"][0]
        if g["target"]:
            t = f'{head}\n\n{mention(h)} challenged <a href="tg://user?id={g["target"]}">{esc(g["tname"])}</a>!\n'
            kb = [[B("✅ Accept", callback_data=f"pvp:{c}:acc"), B("❌ Decline", callback_data=f"pvp:{c}:dec")]]
        else:
            t = f"{head}\n\n{mention(h)} wants a match! Tap Join to play.\n"
            kb = [[B("🎮 Join", callback_data=f"pvp:{c}:acc"), B("🚫 Cancel", callback_data=f"pvp:{c}:dec")]]
        t += f"Budget {BUDGET} Cr each · {SLOTS} players · {MAXSKIP} skips each\n⏳ Expires in {INVITE_S}s"
        return t, M(kb)
    if g["phase"] == "abort": return f"{head}\n\n❌ {esc(g['result']['abort'])}", None
    if g["phase"] == "done" and g["result"] and "abort" in g["result"]:
        return f"{head}\n\n❌ {esc(g['result']['abort'])}", None
    if g["phase"] == "done":
        m = g["result"]; w = m["winner"]
        t = f"{head} · RESULT\n\n{scoreline(g, m)}\n\n"
        t += "🤝 <b>Match drawn</b>" if w is None and m["how"] == "draw" else ("🤝 <b>Match tied</b>" if w is None else f'🏆 <b>{esc(g["ps"][w]["name"])}</b> won by {m["how"]}')
        t += f'\n📊 Pre-match win chance: {m["prob"][0]}% – {m["prob"][1]}%\n\n{stars(g, m)}\n'
        for i in (0, 1): t += f'\n{"🔵" if i == 0 else "🔴"} <b>{esc(g["ps"][i]["name"])}</b> ({BUDGET - g["ps"][i]["budget"]} Cr)\n{sheet(g["ps"][i])}\n'
        return t, None
    t = f"{head}\n\n{line(g, 0)}\n{line(g, 1)}\n\n"
    if g["phase"] == "sim": return t + "⚙️ Simulating the match…", None
    t += card_txt(g["card"], fmt) + "\n\n"
    if g["phase"] == "nom":
        p = g["ps"][g["turn"]]; left = MAXSKIP - p["skips"]
        t += f'{mention(p)}, your call! ⏱ {TURN_S}s'
        kb = [[B(f'✅ Bid {g["card"]["p"]} Cr', callback_data=f"pvp:{c}:bid")]]
        kb[0].append(B(f"⏭ Skip ({left} left)", callback_data=f"pvp:{c}:skip"))
    else:
        h = g["ps"][g["holder"]]; ch = g["ps"][1 - g["holder"]]
        t += f'💰 Bid: <b>{g["price"]} Cr</b> by {mention(h)}\n{mention(ch)}, raise or pass? ⏱ {COUNTER_S}s'
        row = [B(f"+{i}", callback_data=f"pvp:{c}:r{i}") for i in (1, 2, 5) if can_raise(g, 1 - g["holder"], i)]
        kb = [row, [B("🚫 Pass", callback_data=f"pvp:{c}:pass")]] if row else [[B("🚫 Pass", callback_data=f"pvp:{c}:pass")]]
    if g["log"]: t += "\n\n" + "\n".join(g["log"][-4:])
    return t, M(kb)

# ---------------- telegram layer ----------------
def _drop(g):
    games.pop(g["chat"], None)
    for p in g["ps"]: user_game.pop(p["uid"], None)

async def refresh(g, bot):
    async with g["lock"]:
        if g["phase"] == "sim":
            await _edit(g, bot)
            await asyncio.to_thread(run_match, g)
        txt, kb = render(g)
        await _edit(g, bot, (txt, kb))
        if g["phase"] == "done":
            try: await bot.unpin_chat_message(g["chat"], g["msg"])
            except Exception: pass
            _drop(g)
        else: arm(g, bot)

async def _edit(g, bot, tk=None):
    txt, kb = tk or render(g)
    try: await bot.edit_message_text(txt, chat_id=g["chat"], message_id=g["msg"], reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
    except Exception as e:
        if "not modified" not in str(e).lower(): print("pvp edit:", e)

def arm(g, bot):
    g["ver"] += 1; tok = g["ver"]
    secs = {"invite": INVITE_S, "nom": TURN_S, "cnt": COUNTER_S}.get(g["phase"])
    if secs: asyncio.create_task(_timer(g, bot, tok, secs))

async def _timer(g, bot, tok, secs):
    await asyncio.sleep(secs)
    if g["ver"] != tok or g["chat"] not in games or games[g["chat"]] is not g: return
    if g["phase"] == "invite":
        g["phase"] = "done"; g["result"] = dict(abort="Challenge expired.")
    else: timeout(g)
    await refresh(g, bot)

async def cmd(update, ctx):
    m = update.effective_message; chat = update.effective_chat; u = update.effective_user
    if not m or not u: return
    name = (m.text or "").split()[0][1:].split("@")[0].lower()
    fmt = CMDS.get(name)
    if not fmt: return
    if chat.type == "private": return await m.reply_text("Use this command in a group chat.")
    if not pool_for(fmt): return await m.reply_text("Player data not loaded (pvp_players.json missing).")
    if chat.id in games: return await m.reply_text("A PvP game is already running in this chat.")
    if u.id in user_game: return await m.reply_text("You are already in a PvP game.")
    t = None; r = m.reply_to_message
    if r and r.from_user and not r.from_user.is_bot and r.from_user.id != u.id: t = r.from_user
    if t and t.id in user_game: return await m.reply_text("That player is busy in another PvP game.")
    g = new_game(chat.id, fmt, u, t); games[chat.id] = g; user_game[u.id] = chat.id
    txt, kb = render(g); msg = await m.reply_html(txt, reply_markup=kb, disable_web_page_preview=True)
    g["msg"] = msg.message_id; arm(g, ctx.bot)

async def _cb(update, ctx):
    from telegram.ext import ApplicationHandlerStop
    q = update.callback_query; u = q.from_user
    try:
        _, chat, act = q.data.split(":"); g = games.get(int(chat))
    except Exception: g = None
    if not g or g["msg"] != (q.message.message_id if q.message else None):
        await q.answer("This game has ended.", show_alert=True); raise ApplicationHandlerStop
    err = None
    if g["phase"] == "invite":
        h = g["ps"][0]
        if act == "dec":
            if u.id not in (h["uid"], g["target"]): err = "Only the players can do this."
            else: g["phase"] = "done"; g["result"] = dict(abort="Challenge cancelled.")
        elif act == "acc":
            if u.id == h["uid"]: err = "Wait for an opponent!"
            elif g["target"] and u.id != g["target"]: err = "This challenge isn't for you."
            elif u.id in user_game: err = "You are already in a PvP game."
            else:
                g["ps"].append(dict(uid=u.id, name=(u.first_name or "Player")[:20], budget=BUDGET, skips=0, team=[], paid=[]))
                user_game[u.id] = g["chat"]; start_draft(g)
                try: await ctx.bot.pin_chat_message(g["chat"], g["msg"], disable_notification=True)
                except Exception: pass
        else: err = "Not available."
    else:
        fn = {"bid": lambda: act_bid(g, u.id), "skip": lambda: act_skip(g, u.id), "pass": lambda: act_pass(g, u.id),
              "r1": lambda: act_raise(g, u.id, 1), "r2": lambda: act_raise(g, u.id, 2), "r5": lambda: act_raise(g, u.id, 5)}.get(act)
        if u.id not in (p["uid"] for p in g["ps"]): err = "You are not in this game."
        elif fn: err = fn()
        else: err = "Unknown action."
    await q.answer(err or "", show_alert=bool(err))
    if not err: await refresh(g, ctx.bot)
    raise ApplicationHandlerStop

async def cb(update, ctx):
    from telegram.ext import ApplicationHandlerStop
    import traceback
    q = update.callback_query
    print("pvp cb fired:", q.data if q else None, "by", q.from_user.id if q else None, flush=True)
    try: await _cb(update, ctx)
    except ApplicationHandlerStop: raise
    except Exception as e:
        traceback.print_exc()
        try: await q.answer("PvP error: " + type(e).__name__ + ": " + str(e)[:150], show_alert=True)
        except Exception: pass
        raise ApplicationHandlerStop

def register(app):
    from telegram.ext import CommandHandler, CallbackQueryHandler
    for c in CMDS: app.add_handler(CommandHandler(c, cmd))
    app.add_handler(CallbackQueryHandler(cb, pattern=r"^pvp:"), group=-1)
