import asyncio, html, os, random, re, sqlite3, time
from collections import defaultdict, deque

from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command, CommandStart, or_f
from aiogram.types import (CallbackQuery, ChatPermissions, Message,
                           FSInputFile, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb)

OWNER_ID = int(os.getenv("OWNER_ID", "0"))
db = sqlite3.connect(os.getenv("DB_PATH", "bot.db"))
db.executescript("""
CREATE TABLE IF NOT EXISTS chats(chat INTEGER PRIMARY KEY, title TEXT, rules TEXT DEFAULT '',
 welcome TEXT DEFAULT '', links INT DEFAULT 0, flood INT DEFAULT 1, rp INT DEFAULT 1,
 greet INT DEFAULT 1, warn_limit INT DEFAULT 3);
CREATE TABLE IF NOT EXISTS users(chat INT, user INT, name TEXT, username TEXT, rank INT DEFAULT 0,
 msgs INT DEFAULT 0, warns INT DEFAULT 0, rep INT DEFAULT 0, spouse INT DEFAULT 0, PRIMARY KEY(chat,user));
CREATE TABLE IF NOT EXISTS triggers(chat INT, word TEXT, answer TEXT, PRIMARY KEY(chat,word));
CREATE TABLE IF NOT EXISTS seen(user INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS awards(chat INT, user INT, title TEXT);
""")
for col in ("coins INT DEFAULT 0", "bonus_at INT DEFAULT 0"):
    try:
        db.execute(f"ALTER TABLE users ADD COLUMN {col}")
    except sqlite3.OperationalError:
        pass  # колонка уже есть
RANKS = ["Участник", "Мл. модератор", "Ст. модератор", "Админ", "Создатель"]
TOGGLES = {"links": "Антиссылки", "flood": "Антифлуд", "rp": "РП-команды", "greet": "Приветствие"}
RP = {"обнять": "обнял(а)", "поцеловать": "поцеловал(а)", "ударить": "ударил(а)",
      "погладить": "погладил(а)", "пожать руку": "пожал(а) руку"}
flood = defaultdict(lambda: deque(maxlen=6))
rep_cd, proposals = {}, {}
dp = Dispatcher()

def q(sql, *a):
    cur = db.execute(sql, a)
    rows = cur.fetchall()
    db.commit()
    return rows

def chat_row(cid):
    keys = "rules welcome links flood rp greet warn_limit".split()
    return dict(zip(keys, q(f"SELECT {','.join(keys)} FROM chats WHERE chat=?", cid)[0]))

def touch(cid, u, count=0):
    q("""INSERT INTO users(chat,user,name,username,msgs) VALUES(?,?,?,?,?)
         ON CONFLICT(chat,user) DO UPDATE SET name=excluded.name, username=excluded.username,
         msgs=msgs+excluded.msgs""", cid, u.id, u.full_name, (u.username or "").lower(), count)

def get(cid, uid, col):
    r = q(f"SELECT {col} FROM users WHERE chat=? AND user=?", cid, uid)
    return r[0][0] if r else 0

def put(cid, uid, col, val):
    q("INSERT OR IGNORE INTO users(chat,user,name) VALUES(?,?,?)", cid, uid, str(uid))
    q(f"UPDATE users SET {col}=? WHERE chat=? AND user=?", val, cid, uid)

def link(cid, uid):
    return f'<a href="tg://user?id={uid}">{html.escape(str(get(cid, uid, "name") or uid))}</a>'

async def rank(bot, cid, uid):
    if uid == OWNER_ID:9093820627
        return 4
    m = await bot.get_chat_member(cid, uid)
    if m.status == "creator":
        return 4
    if m.status == "administrator":
        return max(3, get(cid, uid, "rank"))
    return get(cid, uid, "rank")

def parse_target(m, rest):
    """Возвращает (user_id, остаток текста)."""
    words = rest.split(maxsplit=1)
    first = words[0] if words else ""
    tail = words[1] if len(words) > 1 else ""
    if first.startswith("@"):
        r = q("SELECT user FROM users WHERE chat=? AND username=?", m.chat.id, first[1:].lower())
        return (r[0][0] if r else None), tail
    if first.isdigit() and len(first) > 5:
        return int(first), tail
    r = m.reply_to_message
    if r and r.from_user and not r.forum_topic_created:
        touch(m.chat.id, r.from_user)
        return r.from_user.id, rest
    return None, rest

def duration(text):
    x = re.match(r"(\d+)\s*(мин|м|час|ч|дн|день|дня|дней|д)\b", text)
    if not x:
        return None, text
    n, unit = int(x[1]), x[2]
    sec = n * (60 if unit.startswith("м") else 3600 if unit.startswith("ч") else 86400)
    return min(max(sec, 60), 366 * 86400), text[x.end():].strip()

async def moderate(m, bot, cmd, rest):
    cid, me = m.chat.id, m.from_user.id
    need = {"мут": 1, "размут": 1, "варн": 1, "снять варн": 1, "кик": 2,
            "бан": 2, "разбан": 2, "повысить": 3, "понизить": 3}[cmd]
    mine = await rank(bot, cid, me)
    if mine < need:
        return await m.reply(f"Нужен ранг «{RANKS[need]}» или выше.")
    uid, rest = parse_target(m, rest)
    if not uid:
        return await m.reply("Ответьте на сообщение участника или укажите @username / ID.")
    theirs = await rank(bot, cid, uid)
    if uid == me or theirs >= mine:
        return await m.reply("Нельзя применить это к себе, равному или старшему.")
    who = link(cid, uid)
    if cmd in ("повысить", "понизить"):
        new = get(cid, uid, "rank") + (1 if cmd == "повысить" else -1)
        new = max(0, min(new, mine - 1, 3))
        put(cid, uid, "rank", new)
        return await m.answer(f"{who}: теперь «{RANKS[new]}».")
    if cmd == "снять варн":
        put(cid, uid, "warns", max(0, get(cid, uid, "warns") - 1))
        return await m.answer(f"С {who} снят варн.")
    if cmd == "варн":
        n, lim = get(cid, uid, "warns") + 1, chat_row(cid)["warn_limit"]
        if n >= lim:
            await bot.ban_chat_member(cid, uid)
            put(cid, uid, "warns", 0)
            return await m.answer(f"⛔ {who}: {n}/{lim} варнов, бан.")
        put(cid, uid, "warns", n)
        return await m.answer(f"⚠️ {who}: варн {n}/{lim}. {html.escape(rest)}")
    if cmd == "мут":
        sec, reason = duration(rest)
        sec = sec or 3600
        await bot.restrict_chat_member(cid, uid, ChatPermissions(can_send_messages=False),
                                       until_date=int(time.time()) + sec)
        return await m.answer(f"🔇 {who}: мут на {sec // 60} мин. {html.escape(reason)}")
    if cmd == "размут":
        chat = await bot.get_chat(cid)
        await bot.restrict_chat_member(cid, uid, chat.permissions)
        return await m.answer(f"🔊 {who} снова может писать.")
    if cmd == "разбан":
        await bot.unban_chat_member(cid, uid, only_if_banned=True)
        return await m.answer(f"✅ {who} разбанен.")
    await bot.ban_chat_member(cid, uid)
    if cmd == "кик":
        await bot.unban_chat_member(cid, uid)
    await m.answer(f"⛔ {who}: {cmd}. {html.escape(rest)}")

# ---------- Панель чата и панель владельца ----------
def panel_kb(cid):
    c = chat_row(cid)
    rows = [[Btn(text=f"{'✅' if c[k] else '❌'} {v}", callback_data=f"p:{cid}:{k}")]
            for k, v in TOGGLES.items()]
    rows.append([Btn(text="➖", callback_data=f"p:{cid}:less"),
                 Btn(text=f"Лимит варнов: {c['warn_limit']}", callback_data="noop"),
                 Btn(text="➕", callback_data=f"p:{cid}:more")])
    rows.append([Btn(text="✖️ Закрыть", callback_data=f"p:{cid}:close")])
    return Kb(inline_keyboard=rows)

ADMIN_KB = Kb(inline_keyboard=[[Btn(text="📊 Статистика", callback_data="a:stats"),
                                Btn(text="💬 Чаты", callback_data="a:chats")]])

VIDEO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "menu.mp4")
PAGES = {
    "main": "🛡 <b>CONTROL KGBOT</b> — твой защитник Telegram\n\n"
            "Блокирую спам, защищаю от рекламщиков и держу чат чистым.\n"
            "Добавьте меня в группу админом и напишите «панель».",
    "mod": "👮 <b>Модерация</b> (ответом или с @username)\n\nмут 30 мин · размут\nварн · снять варн\n"
           "кик · бан · разбан\nповысить · понизить\nкто админ\n-чат · +чат\nрепорт",
    "guard": "🛡 <b>Защита чата</b>\n\nНапишите в группе «панель» и включите:\n• антиссылки\n• антифлуд",
    "fun": "🎭 <b>Общение</b>\n\nкто я · кто ты · топ\n+ (репутация)\nбрак · развод\n"
           "обнять · поцеловать · погладить · ударить · пожать руку",
    "coins": "💰 <b>Монеты и награды</b>\n\nбонус (раз в сутки)\nмешок\nпередать 50\n"
             "наградить текст · награды",
    "set": "⚙️ <b>Настройка чата</b>\n\nпанель\n+правила текст · правила\n+приветствие Привет, {name}\n"
           "+триггер слово = ответ\n-триггер слово\nпинг",
}

async def menu_kb(bot):
    me = await bot.me()
    b = lambda t, p: Btn(text=t, callback_data=f"menu:{p}")
    return Kb(inline_keyboard=[
        [Btn(text="➕ Добавить в группу",
             url=f"https://t.me/{me.username}?startgroup=1&admin=delete_messages+restrict_members")],
        [b("👮 Модерация", "mod"), b("🛡 Защита", "guard")],
        [b("🎭 Общение", "fun"), b("💰 Монеты", "coins")],
        [b("⚙️ Настройка", "set"), b("🏠 Главная", "main")]])

@dp.message(or_f(CommandStart(), F.text.lower().in_({"старт", "меню"})), F.chat.type == "private")
async def start(m: Message, bot: Bot):
    q("INSERT OR IGNORE INTO seen VALUES(?)", m.from_user.id)
    kb = await menu_kb(bot)
    if os.path.exists(VIDEO):
        await m.answer_video(FSInputFile(VIDEO), caption=PAGES["main"], reply_markup=kb)
    else:
        await m.answer(PAGES["main"], reply_markup=kb)

@dp.callback_query(F.data.startswith("menu:"))
async def menu_click(c: CallbackQuery, bot: Bot):
    text, kb = PAGES[c.data.split(":")[1]], await menu_kb(bot)
    try:
        if c.message.video:
            await c.message.edit_caption(caption=text, reply_markup=kb)
        else:
            await c.message.edit_text(text, reply_markup=kb)
    except Exception:
        pass  # та же страница
    await c.answer()

@dp.message(or_f(Command("panel"), F.text.lower() == "панель"), F.chat.type.in_({"group", "supergroup"}))
async def panel(m: Message, bot: Bot):
    if not m.from_user or await rank(bot, m.chat.id, m.from_user.id) < 3:
        return await m.reply("Панель доступна только админам.")
    q("INSERT OR IGNORE INTO chats(chat,title) VALUES(?,?)", m.chat.id, m.chat.title)
    await m.answer("⚙️ Настройки чата", reply_markup=panel_kb(m.chat.id))

@dp.message(or_f(Command("admin"), F.text.lower() == "админ"), F.chat.type == "private", F.from_user.id == OWNER_ID)
async def admin(m: Message):
    await m.answer("👑 Панель владельца\nРассылка: рассылка текст", reply_markup=ADMIN_KB)

@dp.message(or_f(Command("send"), F.text.regexp(r"(?i)^рассылка(\s|$)")), F.chat.type == "private", F.from_user.id == OWNER_ID)
async def send(m: Message, bot: Bot):
    text = (m.text.split(maxsplit=1) + [""])[1]
    if not text:
        return await m.answer("Напишите: рассылка текст")
    ok = 0
    for (i,) in q("SELECT user FROM seen UNION SELECT chat FROM chats"):
        try:
            await bot.send_message(i, text, parse_mode=None)
            ok += 1
        except Exception:
            pass
        await asyncio.sleep(0.05)
    await m.answer(f"Доставлено: {ok}")

@dp.callback_query(F.data == "noop")
async def noop(c: CallbackQuery):
    await c.answer()

@dp.callback_query(F.data.startswith("p:"))
async def panel_click(c: CallbackQuery, bot: Bot):
    _, cid, key = c.data.split(":")
    cid = int(cid)
    if await rank(bot, cid, c.from_user.id) < 3:
        return await c.answer("Только для админов", show_alert=True)
    if key == "close":
        return await c.message.delete()
    if key in TOGGLES:
        q(f"UPDATE chats SET {key}=1-{key} WHERE chat=?", cid)
    else:
        n = chat_row(cid)["warn_limit"] + (1 if key == "more" else -1)
        q("UPDATE chats SET warn_limit=? WHERE chat=?", max(2, min(n, 10)), cid)
    try:
        await c.message.edit_reply_markup(reply_markup=panel_kb(cid))
    except Exception:
        pass
    await c.answer("Сохранено")

@dp.callback_query(F.data.startswith("a:"))
async def admin_click(c: CallbackQuery):
    if c.from_user.id != OWNER_ID:
        return await c.answer()
    if c.data == "a:stats":
        chats, users, msgs = q("""SELECT (SELECT COUNT(*) FROM chats),
            COUNT(DISTINCT user), COALESCE(SUM(msgs),0) FROM users""")[0]
        text = f"Чатов: {chats}\nУчастников: {users}\nСообщений: {msgs}"
    else:
        text = "\n".join(f"• {html.escape(t or '?')} <code>{i}</code>"
                         for i, t in q("SELECT chat,title FROM chats LIMIT 40")) or "Пока нет чатов."
    await c.message.answer(text)
    await c.answer()

@dp.callback_query(F.data.startswith("m:"))
async def marry(c: CallbackQuery):
    _, answer = c.data.split(":")
    cid = c.message.chat.id
    key = (cid, c.message.message_id)
    if key not in proposals or proposals[key][1] != c.from_user.id:
        return await c.answer("Это предложение не вам.", show_alert=True)
    a, b = proposals.pop(key)
    if answer == "yes" and not get(cid, a, "spouse") and not get(cid, b, "spouse"):
        put(cid, a, "spouse", b)
        put(cid, b, "spouse", a)
        await c.message.edit_text(f"💍 {link(cid, a)} и {link(cid, b)} теперь в браке!")
    else:
        await c.message.edit_text("💔 Брак не состоялся.")

# ---------- Сообщения в группе ----------
HELP = """<b>Модерация</b> (ответом или с @username):
мут 30 мин, размут, варн, снять варн, кик, бан, разбан, повысить, понизить
<b>Чат</b>: кто админ, панель, правила, +правила, +приветствие ({name}), +триггер слово = ответ, -триггер слово, репорт
<b>Общение</b>: кто я, топ, + (репутация), брак, развод, обнять, поцеловать, погладить, ударить, пожать руку"""

@dp.message(F.chat.type.in_({"group", "supergroup"}), F.new_chat_members)
async def joined(m: Message):
    q("INSERT OR IGNORE INTO chats(chat,title) VALUES(?,?)", m.chat.id, m.chat.title)
    c = chat_row(m.chat.id)
    for u in m.new_chat_members:
        if u.is_bot:
            continue
        touch(m.chat.id, u)
        if c["greet"]:
            tpl = html.escape(c["welcome"] or "Добро пожаловать, {name}!")
            await m.answer(tpl.replace("{name}", link(m.chat.id, u.id)))

@dp.message(F.chat.type.in_({"group", "supergroup"}))
@dp.edited_message(F.chat.type.in_({"group", "supergroup"}))
async def group(m: Message, bot: Bot):
    u = m.from_user
    # анонимные админы и посты каналов пропускаем
    if not u or u.is_bot or m.sender_chat:
        return
    cid, raw = m.chat.id, (m.text or m.caption or "").strip()
    text = raw.lower()
    q("INSERT OR IGNORE INTO chats(chat,title) VALUES(?,?)", cid, m.chat.title)
    touch(cid, u, 0 if m.edit_date else 1)
    c = chat_row(cid)

    has_link = any(e.type in ("url", "text_link") for e in (m.entities or m.caption_entities or []))
    if c["links"] and has_link and await rank(bot, cid, u.id) == 0:
        return await m.delete()
    if m.edit_date:
        return
    if c["flood"]:
        d = flood[cid, u.id]
        d.append(time.monotonic())
        if len(d) == 6 and d[-1] - d[0] < 5 and await rank(bot, cid, u.id) == 0:
            d.clear()
            await bot.restrict_chat_member(cid, u.id, ChatPermissions(can_send_messages=False),
                                           until_date=int(time.time()) + 600)
            return await m.answer(f"🔇 {link(cid, u.id)}: флуд, мут 10 мин.")
    if not raw:
        return

    x = re.match(r"(снять варн|размут|разбан|повысить|понизить|мут|варн|кик|бан)(?:\s+|$)(.*)", text, re.S)
    if x:
        # «бан» внутри обычной фразы не должен срабатывать
        rest = x[2]
        if not rest or rest.startswith("@") or rest[0].isdigit() or m.reply_to_message:
            return await moderate(m, bot, x[1], rest)

    if text == "помощь":
        return await m.answer(HELP)
    if text in ("кто админ", "админы"):
        ranks, names, hidden = {}, {}, set()
        for adm in await bot.get_chat_administrators(cid):
            if adm.user.is_bot:
                continue
            if adm.is_anonymous:  # анонимных админов не раскрываем
                hidden.add(adm.user.id)
                continue
            names[adm.user.id] = adm.user.full_name
            ranks[adm.user.id] = 4 if adm.status == "creator" else max(3, get(cid, adm.user.id, "rank"))
        for uid, name, r in q("SELECT user,name,rank FROM users WHERE chat=? AND rank>0", cid):
            if uid not in hidden:
                names.setdefault(uid, name)
                ranks.setdefault(uid, r)
        blocks = []
        for r in (4, 3, 2, 1):
            people = [f'• <a href="https://t.me/{get(cid, i, "username")}">{html.escape(names[i])}</a>'
                      if get(cid, i, "username") else f"• {html.escape(names[i])}"
                      for i in ranks if ranks[i] == r]
            if people:
                blocks.append(f"{'⭐' * r} <b>{RANKS[r]}</b>\n" + "\n".join(people))
        return await m.answer("\n\n".join(blocks) or "Админы скрыты.", disable_web_page_preview=True)
    if text == "пинг":
        return await m.reply("Понг")
    if text in ("-чат", "+чат"):
        if await rank(bot, cid, u.id) < 3:
            return await m.reply("Только для админов.")
        opened = text == "+чат"
        await bot.set_chat_permissions(cid, ChatPermissions(
            can_send_messages=opened, can_send_audios=opened, can_send_documents=opened,
            can_send_photos=opened, can_send_videos=opened, can_send_video_notes=opened,
            can_send_voice_notes=opened, can_send_polls=opened, can_send_other_messages=opened))
        return await m.answer("🔓 Чат открыт." if opened else "🔒 Чат закрыт.")
    if text == "бонус":
        left = get(cid, u.id, "bonus_at") + 86400 - int(time.time())
        if left > 0:
            return await m.reply(f"Следующий бонус через {left // 3600} ч {left % 3600 // 60} мин.")
        n = random.randint(10, 100)
        put(cid, u.id, "coins", get(cid, u.id, "coins") + n)
        put(cid, u.id, "bonus_at", int(time.time()))
        return await m.reply(f"💰 +{n} монет.")
    if text == "мешок":
        return await m.reply(f"💰 Монет: {get(cid, u.id, 'coins')}")
    if text == "награды":
        who = m.reply_to_message.from_user.id if m.reply_to_message else u.id
        rows = q("SELECT title FROM awards WHERE chat=? AND user=? ORDER BY rowid DESC LIMIT 15", cid, who)
        return await m.reply("\n".join(f"🏅 {html.escape(t)}" for (t,) in rows) or "Наград пока нет.")
    if text == "правила":
        return await m.answer(html.escape(c["rules"]) or "Правила не заданы.")
    x = re.match(r"\+(правила|приветствие)\s+(.+)", raw, re.S | re.I)
    if x:
        if await rank(bot, cid, u.id) < 3:
            return await m.reply("Только для админов.")
        col = "rules" if x[1].lower() == "правила" else "welcome"
        q(f"UPDATE chats SET {col}=? WHERE chat=?", x[2][:3000], cid)
        return await m.reply("Сохранено.")
    x = re.match(r"([+-])триггер\s+([^=]+)(?:=(.+))?", raw, re.S | re.I)
    if x:
        if await rank(bot, cid, u.id) < 2:
            return await m.reply("Нужен ранг «Ст. модератор».")
        word = x[2].strip().lower()
        if x[1] == "-":
            q("DELETE FROM triggers WHERE chat=? AND word=?", cid, word)
        elif x[3]:
            q("INSERT OR REPLACE INTO triggers VALUES(?,?,?)", cid, word, x[3].strip()[:2000])
        else:
            return await m.reply("Формат: +триггер слово = ответ")
        return await m.reply("Готово.")
    if text == "репорт" and m.reply_to_message:
        admins = await bot.get_chat_administrators(cid)
        tags = "".join(f'<a href="tg://user?id={a.user.id}">\u200b</a>' for a in admins if not a.user.is_bot)
        return await m.reply_to_message.reply(f"🚨 Жалоба отправлена админам.{tags}")
    if text == "кто я":
        return await m.reply(
            f"{link(cid, u.id)}\nРанг: {RANKS[await rank(bot, cid, u.id)]}\n"
            f"Сообщений: {get(cid, u.id, 'msgs')}\nРепутация: {get(cid, u.id, 'rep')}\n"
            f"Варны: {get(cid, u.id, 'warns')}\n"
            f"Брак: {link(cid, get(cid, u.id, 'spouse')) if get(cid, u.id, 'spouse') else 'нет'}")
    if text == "топ":
        rows = q("SELECT user,msgs FROM users WHERE chat=? ORDER BY msgs DESC LIMIT 10", cid)
        return await m.answer("🏆 Топ активных\n" + "\n".join(
            f"{i}. {html.escape(get(cid, uid, 'name'))}: {n}" for i, (uid, n) in enumerate(rows, 1)))

    other = m.reply_to_message.from_user if m.reply_to_message else None
    if other and not other.is_bot and other.id != u.id:
        touch(cid, other)
        x = re.match(r"передать\s+(\d{1,9})$", text)
        if x:
            n, have = int(x[1]), get(cid, u.id, "coins")
            if not 0 < n <= have:
                return await m.reply(f"Не хватает монет. У вас: {have}")
            put(cid, u.id, "coins", have - n)
            put(cid, other.id, "coins", get(cid, other.id, "coins") + n)
            return await m.answer(f"💸 {link(cid, u.id)} → {link(cid, other.id)}: {n} монет")
        x = re.match(r"наградить\s+(.+)", raw, re.I | re.S)
        if x:
            if await rank(bot, cid, u.id) < 2:
                return await m.reply("Нужен ранг «Ст. модератор».")
            q("INSERT INTO awards VALUES(?,?,?)", cid, other.id, x[1][:100])
            return await m.answer(f"🏅 {link(cid, other.id)} получает награду.")
        if text == "кто ты":
            return await m.reply(
                f"{link(cid, other.id)}\nРанг: {RANKS[await rank(bot, cid, other.id)]}\n"
                f"Сообщений: {get(cid, other.id, 'msgs')}\nРепутация: {get(cid, other.id, 'rep')}")
        if text == "+" and time.time() - rep_cd.get((cid, u.id), 0) > 60:
            rep_cd[cid, u.id] = time.time()
            put(cid, other.id, "rep", get(cid, other.id, "rep") + 1)
            return await m.answer(f"👍 Репутация {link(cid, other.id)}: {get(cid, other.id, 'rep')}")
        if c["rp"] and text in RP:
            return await m.answer(f"{link(cid, u.id)} {RP[text]} {link(cid, other.id)}")
        if text == "брак":
            if get(cid, u.id, "spouse") or get(cid, other.id, "spouse"):
                return await m.reply("Кто-то из вас уже в браке.")
            kb = Kb(inline_keyboard=[[Btn(text="💍 Да", callback_data="m:yes"),
                                      Btn(text="Нет", callback_data="m:no")]])
            sent = await m.answer(f"{link(cid, other.id)}, вам предложение от {link(cid, u.id)}", reply_markup=kb)
            proposals[cid, sent.message_id] = (u.id, other.id)
            return
    if text == "развод" and get(cid, u.id, "spouse"):
        put(cid, get(cid, u.id, "spouse"), "spouse", 0)
        put(cid, u.id, "spouse", 0)
        return await m.reply("Брак расторгнут.")
    r = q("SELECT answer FROM triggers WHERE chat=? AND word=?", cid, text)
    if r:
        await m.reply(html.escape(r[0][0]))

@dp.errors()
async def on_error(event):
    print("Ошибка:", repr(event.exception))
    msg = event.update.message
    if msg and "rights" in str(event.exception).lower():
        await msg.answer("Мне не хватает прав администратора для этого действия.")
    return True

async def main():
    bot = Bot(os.environ["BOT_TOKEN"], default=DefaultBotProperties(parse_mode="HTML"))
    app = web.Application()  # порт нужен для Render Web Service
    app.router.add_get("/", lambda r: web.Response(text="ok"))
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "8080"))).start()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
