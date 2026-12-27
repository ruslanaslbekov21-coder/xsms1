import asyncio, html, os, random, re, sqlite3, time
from collections import defaultdict, deque

from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart, or_f
from aiogram.types import (CallbackQuery, ChatPermissions, Message,
                           FSInputFile, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb)

# токен можно положить в файл .env строкой BOT_TOKEN=...
if os.path.exists(".env"):
    for line in open(".env", encoding="utf-8-sig"):
        if "=" in line and not line.startswith("#"):
            k, v = line.strip().split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("\"'"))

OWNER_ID = int(os.getenv("OWNER_ID") or 9093820627)
CREATORS = {"xbank_admin"}  # создатели во всех чатах; ID запоминается при первой встрече
ADMINS = {9220014250}  # админы бота во всех чатах (ранг «Админ»)
db = sqlite3.connect(os.getenv("DB_PATH", "bot.db"))
db.executescript("""
CREATE TABLE IF NOT EXISTS chats(chat INTEGER PRIMARY KEY, title TEXT, rules TEXT DEFAULT '',
 welcome TEXT DEFAULT '', links INT DEFAULT 0, flood INT DEFAULT 1, rp INT DEFAULT 1,
 greet INT DEFAULT 1, warn_limit INT DEFAULT 3);
CREATE TABLE IF NOT EXISTS users(chat INT, user INT, name TEXT, username TEXT, rank INT DEFAULT 0,
 msgs INT DEFAULT 0, warns INT DEFAULT 0, rep INT DEFAULT 0, spouse INT DEFAULT 0, PRIMARY KEY(chat,user));
CREATE TABLE IF NOT EXISTS triggers(chat INT, word TEXT, answer TEXT, PRIMARY KEY(chat,word));
CREATE TABLE IF NOT EXISTS seen(user INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS access(chat INT, cmd TEXT, level INT, PRIMARY KEY(chat,cmd));
CREATE TABLE IF NOT EXISTS bound(username TEXT PRIMARY KEY, user INT);
CREATE TABLE IF NOT EXISTS gifts(chat INT, msg INT, amount INT, opens INT, host INT, winner INT DEFAULT 0, PRIMARY KEY(chat,msg));
CREATE TABLE IF NOT EXISTS awards(chat INT, user INT, title TEXT);
CREATE TABLE IF NOT EXISTS daily(chat INT, user INT, day INT, n INT, PRIMARY KEY(chat,user,day));
""")
for col in ("coins INT DEFAULT 0", "bonus_at INT DEFAULT 0", "spam INT DEFAULT 0"):
    try:
        table = "chats" if col.startswith("spam") else "users"
        db.execute(f"ALTER TABLE {table} ADD COLUMN {col}")
    except sqlite3.OperationalError:
        pass  # колонка уже есть
try:
    db.execute("ALTER TABLE gifts ADD COLUMN xid TEXT DEFAULT ''")
except sqlite3.OperationalError:
    pass  # колонка уже есть
RANKS = ["Участник", "Модератор", "Старший модератор", "Младший админ", "Старший админ", "Создатель"]
TITLES = {5: "Создатели", 4: "Старший админ", 3: "Младшие админы", 2: "Старшие модераторы", 1: "Модераторы"}
TOGGLES = {"spam": "Антиспам", "links": "Антиссылки", "flood": "Антифлуд", "rp": "РП-команды", "greet": "Приветствие"}
RP = {"обнять": "обнял(а)", "поцеловать": "поцеловал(а)", "ударить": "ударил(а)",
      "погладить": "погладил(а)", "пожать руку": "пожал(а) руку"}
flood = defaultdict(lambda: deque(maxlen=6))
rep_cd, proposals, call_cd = {}, {}, {}
dp = Dispatcher()

# премиум-эмодзи: обычный значок -> (ID, значок самого премиум-эмодзи)
PREMIUM = {e: (i, e) for e, i in {
    "⚙️": "5341715473882955310", "🥇": "5440539497383087970", "🥈": "5447203607294265305",
    "🥉": "5453902265922376865", "🔊": "5388632425314140043", "👍": "5337080053119336309",
    "🔝": "5415655814079723871", "⏸": "5359543311897998264", "💎": "5427168083074628963",
    "🖥": "5282843764451195532", "🔴": "5411225014148014586", "❌": "5210952531676504517",
    "🔔": "5458603043203327669", "📊": "5231200819986047254", "🚀": "5188481279963715781",
    "✍️": "5197269100878907942", "⏱": "5382194935057372936", "🟢": "5416081784641168838",
    "⬇️": "5406745015365943482", "🚨": "5395695537687123235"}.items()}
for plain, like in {"📢": "🔊", "🏆": "🔝", "💰": "💎", "✖️": "❌"}.items():
    PREMIUM[plain] = PREMIUM[like]
EMOJI_RE = re.compile("|".join(map(re.escape, PREMIUM)))

def fancy_text(text):
    return EMOJI_RE.sub(lambda x: '<tg-emoji emoji-id="%s">%s</tg-emoji>' % PREMIUM[x[0]], text)

def fancy_button(btn):
    x = EMOJI_RE.match(btn.text)
    if not x:
        return btn
    return btn.model_copy(update={"text": btn.text[x.end():].strip() or " ",
                                  "icon_custom_emoji_id": PREMIUM[x[0]][0]})

async def premium(make_request, bot, method):
    """Подставляет премиум-эмодзи во все сообщения бота."""
    update = {}
    if getattr(method, "parse_mode", None) is not None:  # рассылку без разметки не трогаем
        for field in ("text", "caption"):
            value = getattr(method, field, None)
            if isinstance(value, str) and EMOJI_RE.search(value):
                update[field] = fancy_text(value)
    markup = getattr(method, "reply_markup", None)
    if isinstance(markup, Kb):
        rows = [[fancy_button(b) for b in row] for row in markup.inline_keyboard]
        if rows != markup.inline_keyboard:
            update["reply_markup"] = Kb(inline_keyboard=rows)
    if not update:
        return await make_request(bot, method)
    try:
        return await make_request(bot, method.model_copy(update=update))
    except TelegramBadRequest:  # Telegram не принял премиум-эмодзи: шлём обычные
        return await make_request(bot, method)

def q(sql, *a):
    cur = db.execute(sql, a)
    rows = cur.fetchall()
    db.commit()
    return rows

def today():
    return int(time.time() + 6 * 3600) // 86400  # сутки по Бишкеку (UTC+6)

def stats(cid, days):
    since = today() - days + 1 if days else 0
    return q("SELECT user, SUM(n) FROM daily WHERE chat=? AND day>=? GROUP BY user ORDER BY 2 DESC", cid, since)

# минимальный ранг по умолчанию; меняется командой «дк»
ACCESS = {"смс": 2, "смс много": 2, "мут": 1, "размут": 1, "варн": 1, "снять варн": 1, "кик": 2, "бан": 2, "разбан": 2,
          "повысить": 3, "понизить": 3, "пин": 1, "анпин": 1, "триггер": 2, "наградить": 2,
          "созвать всех": 1, "созвать админов": 0, "кто админ": 0, "стата": 0, "топ": 0}
MODERATION = ("смс", "смс много", "мут", "размут", "варн", "снять варн", "кик", "бан", "разбан", "повысить", "понизить")
ALIASES = {"закрепить": "пин", "открепить": "анпин", "открепит": "анпин", "админы": "кто админ",
           "статистика": "стата", "-смс": "смс"}

def need(cid, cmd):
    r = q("SELECT level FROM access WHERE chat=? AND cmd=?", cid, cmd)
    return min(r[0][0] if r else ACCESS[cmd], 5)

def gated(text):
    """Какой команде из таблицы доступа соответствует сообщение."""
    if re.match(r"[+-]триггер\s", text):
        return "триггер"
    for pattern, key in ((r"-смс(\s+1)?$", "смс"), (r"-смс\s+\d+$", "смс много"), (r"(пин|закрепить)$", "пин"), (r"(анпин|открепить|открепит)$", "анпин"),
                         (r"наградить\s", "наградить"), (r"созвать\s+всех\b", "созвать всех"),
                         (r"созвать\s+админов\b", "созвать админов"), (r"(кто админ|админы)$", "кто админ"),
                         (r"(стата|статистика)(\s+(день|сегодня|сутки|неделя|неделю|месяц|вся))?$", "стата"),
                         (r"топ$", "топ")):
        if re.match(pattern, text):
            return key

def chat_row(cid):
    keys = "rules welcome links flood rp greet warn_limit spam".split()
    return dict(zip(keys, q(f"SELECT {','.join(keys)} FROM chats WHERE chat=?", cid)[0]))

def touch(cid, u, count=0):
    if (u.username or "").lower() in CREATORS:  # запоминаем только первого владельца юзернейма
        q("INSERT OR IGNORE INTO bound VALUES(?,?)", u.username.lower(), u.id)
    q("""INSERT INTO users(chat,user,name,username,msgs) VALUES(?,?,?,?,?)
         ON CONFLICT(chat,user) DO UPDATE SET name=excluded.name, username=excluded.username,
         msgs=MAX(msgs,0)+excluded.msgs""", cid, u.id, u.full_name, (u.username or "").lower(), count)

def is_creator(uid):
    return bool(q("SELECT 1 FROM bound WHERE user=?", uid))

def get(cid, uid, col):
    r = q(f"SELECT {col} FROM users WHERE chat=? AND user=?", cid, uid)
    return r[0][0] if r else 0

def put(cid, uid, col, val):
    q("INSERT OR IGNORE INTO users(chat,user,name) VALUES(?,?,?)", cid, uid, str(uid))
    q(f"UPDATE users SET {col}=? WHERE chat=? AND user=?", val, cid, uid)

def link(cid, uid):
    return f'<a href="tg://user?id={uid}">{html.escape(str(get(cid, uid, "name") or uid))}</a>'

async def rank(bot, cid, uid):
    if uid == OWNER_ID or is_creator(uid):
        return 5
    if uid in ADMINS:
        return max(3, get(cid, uid, "rank"))
    m = await bot.get_chat_member(cid, uid)
    if m.status == "creator":
        return 5
    if m.status == "administrator":
        return max(3, get(cid, uid, "rank"))
    return get(cid, uid, "rank")

async def boss(bot, cid, uid):
    """Настоящий создатель чата или владелец бота (не выданный ранг)."""
    return uid == OWNER_ID or (await bot.get_chat_member(cid, uid)).status == "creator"

def undo_kb(kind, uid=0):
    text = {"ban": "✅ Разбанить", "mute": "🔊 Размутить", "open": "🔓 Открыть чат"}[kind]
    return Kb(inline_keyboard=[[Btn(text=text, style="success", callback_data=f"u:{kind}:{uid}")]])

async def set_chat_open(bot, cid, opened):
    await bot.set_chat_permissions(cid, ChatPermissions(
        can_send_messages=opened, can_send_audios=opened, can_send_documents=opened,
        can_send_photos=opened, can_send_videos=opened, can_send_video_notes=opened,
        can_send_voice_notes=opened, can_send_polls=opened, can_send_other_messages=opened))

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
    level = need(cid, cmd)
    mine = await rank(bot, cid, me)
    if mine < level:
        return await m.reply(f"Нужен ранг «{RANKS[level]}» или выше.")
    uid, rest = parse_target(m, rest)
    if not uid:
        return await m.reply("Ответьте на сообщение участника или укажите @username / ID.")
    theirs = await rank(bot, cid, uid)
    i_boss = await boss(bot, cid, me)
    if uid == me or (theirs >= mine and not (i_boss and not await boss(bot, cid, uid))):
        return await m.reply("Нельзя применить это к себе, равному или старшему.")
    who = link(cid, uid)
    if cmd in ("повысить", "понизить"):
        level = re.match(r"[0-5](?!\d)", rest.strip())  # «повысить 4» задаёт ранг сразу
        new = int(level[0]) if level else get(cid, uid, "rank") + (1 if cmd == "повысить" else -1)
        new = max(0, min(new, 5 if i_boss else mine - 1))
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
            return await m.answer(f"⛔ {who}: {n}/{lim} варнов, бан.", reply_markup=undo_kb("ban", uid))
        put(cid, uid, "warns", n)
        return await m.answer(f"⚠️ {who}: варн {n}/{lim}. {html.escape(rest)}")
    if cmd == "мут":
        sec, reason = duration(rest)
        sec = sec or 3600
        await bot.restrict_chat_member(cid, uid, ChatPermissions(can_send_messages=False),
                                       until_date=int(time.time()) + sec)
        return await m.answer(f"🔇 {who}: мут на {sec // 60} мин. {html.escape(reason)}",
                              reply_markup=undo_kb("mute", uid))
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
    await m.answer(f"⛔ {who}: {cmd}. {html.escape(rest)}",
                   reply_markup=undo_kb("ban", uid) if cmd == "бан" else None)

@dp.callback_query(F.data.startswith("u:"))
async def undo_click(c: CallbackQuery, bot: Bot):
    _, kind, uid = c.data.split(":")
    uid, cid = int(uid), c.message.chat.id
    level = 3 if kind == "open" else need(cid, "разбан" if kind == "ban" else "размут")
    if await rank(bot, cid, c.from_user.id) < level:
        return await c.answer(f"Нужен ранг «{RANKS[level]}» или выше.", show_alert=True)
    if kind == "open":
        await set_chat_open(bot, cid, True)
        text = "🔓 Чат открыт."
    elif kind == "ban":
        await bot.unban_chat_member(cid, uid, only_if_banned=True)
        text = f"✅ {link(cid, uid)} разбанен."
    else:
        chat = await bot.get_chat(cid)
        await bot.restrict_chat_member(cid, uid, chat.permissions)
        text = f"🔊 {link(cid, uid)} снова может писать."
    await c.message.edit_text(f"{text}\nНажал(а): {html.escape(c.from_user.full_name)}")
    await c.answer("Готово")

# ---------- Игра «Подарок» ----------
def clock(ts):
    return time.strftime("%H:%M", time.gmtime(ts + 6 * 3600))  # Бишкек

REQUIRED = ("@xBankNEWS", "@xbankchat")  # без подписки подарок не забрать
BOT_LINK = "https://t.me/xBankkg_bot?start=ref_9220014250"

def gift_kb(opened=False):
    return Kb(inline_keyboard=[
        [Btn(text="📢 Канал", url="https://t.me/xBankNEWS"), Btn(text="💬 Чат", url="https://t.me/xbankchat")],
        [Btn(text="🤖 Бот xBank", url=BOT_LINK)],
        [Btn(text="🎁 Забрать подарок" if opened else "⏳ Ждём открытия",
             style="success" if opened else "primary", callback_data="gift")]])

async def subscribed(bot, uid):
    for chat in REQUIRED:
        try:
            m = await bot.get_chat_member(chat, uid)
        except Exception as e:  # не смогли проверить: приз не выдаём
            print("Проверка подписки", chat, repr(e))
            return False
        if m.status in ("left", "kicked") or (m.status == "restricted" and not m.is_member):
            return False
    return True

async def open_gift(bot, chat, msg, amount, opens):
    await asyncio.sleep(max(0, opens - time.time()))
    if not q("SELECT 1 FROM gifts WHERE chat=? AND msg=? AND winner=0", chat, msg):
        return  # отменён или уже забран
    try:
        await bot.edit_message_text(
            f"🎁 <b>Подарок {amount} сом на 1xBet открыт!</b>\nКто нажмёт первым, тот забирает. 18+\nНужна подписка на канал и чат.",
            chat_id=chat, message_id=msg, reply_markup=gift_kb(True))
        await bot.send_message(chat, "🚨 Подарок открыт!", reply_to_message_id=msg)
    except Exception as e:
        print("Подарок:", repr(e))

gift_tasks = set()

def plan_gift(*args):
    task = asyncio.create_task(open_gift(*args))
    gift_tasks.add(task)
    task.add_done_callback(gift_tasks.discard)

async def start_gift(m, bot, amount, when):
    if await rank(bot, m.chat.id, m.from_user.id) < 3:
        return await m.reply("Подарок запускают только админы группы.")
    now = int(time.time())
    if when and ":" in when:
        h, mi = map(int, when.split(":"))
        if h > 23 or mi > 59:
            return await m.reply("Неверное время. Пример: подарок 50 10:00")
        day = (now + 6 * 3600) // 86400 * 86400 - 6 * 3600
        opens = day + h * 3600 + mi * 60
        if opens <= now:
            opens += 86400
    else:
        opens = now + min(int(when or 30), 1440) * 60
    sent = await m.answer(
        f"🎁 <b>Подарок {amount} сом на 1xBet</b>\n"
        f"Откроется через {max(0, round((opens - now) / 60))} мин, в {clock(opens)} (Бишкек). 18+\n"
        "Обязательно подпишитесь на канал и чат.",
        reply_markup=gift_kb())
    q("INSERT OR REPLACE INTO gifts(chat,msg,amount,opens,host) VALUES(?,?,?,?,?)", m.chat.id, sent.message_id, amount, opens, m.from_user.id)
    plan_gift(bot, m.chat.id, sent.message_id, amount, opens)

@dp.callback_query(F.data == "gift")
async def gift_click(c: CallbackQuery, bot: Bot):
    cid, mid = c.message.chat.id, c.message.message_id
    r = q("SELECT amount,opens,host,winner FROM gifts WHERE chat=? AND msg=?", cid, mid)
    if not r or r[0][3]:
        return await c.answer("Подарок уже забрали или отменили.", show_alert=True)
    amount, opens, host, _ = r[0]
    if time.time() < opens:
        return await c.answer(f"Откроется в {clock(opens)} (Бишкек).", show_alert=True)
    if c.from_user.id == host:
        return await c.answer("Свой подарок забрать нельзя.", show_alert=True)
    if not await subscribed(bot, c.from_user.id):
        return await c.answer("Сначала подпишитесь на канал @xBankNEWS и чат @xbankchat, потом нажмите снова.",
                              show_alert=True)
    # пока проверяли подписку, подарок мог забрать другой
    if not q("SELECT 1 FROM gifts WHERE chat=? AND msg=? AND winner=0", cid, mid):
        return await c.answer("Подарок уже забрали.", show_alert=True)
    q("UPDATE gifts SET winner=? WHERE chat=? AND msg=?", c.from_user.id, cid, mid)
    touch(cid, c.from_user)
    await c.message.edit_text(
        f"🏆 Подарок {amount} сом забрал(а) {link(cid, c.from_user.id)}!\n"
        "✍️ Ответьте на это сообщение своим ID 1xBet.")
    await c.answer("Вы выиграли! 🎉", show_alert=True)

async def take_id(m, bot, host, amount):
    """Победитель прислал ID: пересылаем админам в личку."""
    xid = (m.text or "").strip()
    if not (xid.isdigit() and 5 <= len(xid) <= 15):
        return await m.reply("Пришлите только цифры вашего ID 1xBet.")
    cid, mid = m.chat.id, m.reply_to_message.message_id
    admins = {host} | {i for (i,) in q("SELECT user FROM bound")}
    sent = 0
    for admin in admins:
        try:
            await bot.send_message(
                admin, f"🎁 <b>Победитель подарка {amount} сом</b>\nЧат: {html.escape(m.chat.title or '')}\n"
                       f"Игрок: {link(cid, m.from_user.id)}\nID 1xBet: <code>{xid}</code>")
            sent += 1
        except Exception:
            pass  # админ не нажимал «Старт» у бота
    if not sent:
        return await m.reply("Не смог отправить админу. Админ, нажмите «Старт» в личке бота, "
                             "а победитель отправит ID ещё раз.")
    q("UPDATE gifts SET xid=? WHERE chat=? AND msg=?", xid, cid, mid)
    await m.answer(f"✅ ID отправлен админу. {link(cid, m.from_user.id)}, ожидайте.")
    try:
        await m.delete()  # чтобы ID не висел в чате
    except Exception:
        pass

# ---------- Панель чата и панель владельца ----------
def panel_kb(cid):
    c = chat_row(cid)
    rows = [[Btn(text=f"{'🟢' if c[k] else '🔴'} {v}", style="success" if c[k] else "danger", callback_data=f"p:{cid}:{k}")]
            for k, v in TOGGLES.items()]
    rows.append([Btn(text="➖", callback_data=f"p:{cid}:less"),
                 Btn(text=f"Варны: {c['warn_limit']}", callback_data="noop"),
                 Btn(text="➕", callback_data=f"p:{cid}:more")])
    rows.append([Btn(text="✖️ Закрыть", style="danger", callback_data=f"p:{cid}:close")])
    return Kb(inline_keyboard=rows)

ADMIN_KB = Kb(inline_keyboard=[[Btn(text="📊 Статистика", callback_data="a:stats"),
                                Btn(text="💬 Чаты", callback_data="a:chats")]])

VIDEO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "menu.mp4")
def page(title, body):
    return f"<b>{title}</b>\n━━━━━━━━━━━━━━\n<blockquote>{body}</blockquote>"

PAGES = {
    "main": page("🛡 CONTROL KGBOT", "Твой защитник Telegram")
            + "\n🚫 Блокировка спама и рекламы\n👮 Умная модерация\n🎭 Общение, монеты и награды"
            + "\n\n👇 <b>Выберите раздел</b>",
    "mod": page("👮 МОДЕРАЦИЯ", "Ответом на сообщение или с @username")
           + "\n<code>мут 30 мин</code> · <code>размут</code>\n<code>варн</code> · <code>снять варн</code>\n"
             "<code>кик</code> · <code>бан</code> · <code>разбан</code>\n<code>повысить 1–5</code> · <code>понизить</code>\n<code>снять админа</code>\n"
             "<code>кто админ</code> · <code>репорт</code>\n<code>созвать всех</code> · <code>созвать админов</code>\n"
             "<code>-чат</code> · <code>+чат</code>\n<code>пин</code> · <code>анпин</code>\n<code>-смс</code> · <code>-смс 100</code>\n<code>дк</code> · <code>дк кто админ 5</code>",
    "guard": page("🛡 ЗАЩИТА ЧАТА", "Плюс включает, минус выключает")
             + "\n<code>+антиспам</code> · <code>-антиспам</code>\n<code>+антифлуд</code> · <code>-антифлуд</code>\n<code>+ссылки</code> · <code>-ссылки</code>\n<code>+рп</code> · <code>-рп</code>\n<code>+приветствие</code> · <code>-приветствие</code>",
    "fun": page("🎭 ОБЩЕНИЕ", "Часть команд работает ответом на сообщение")
           + "\n<code>кто я</code> · <code>кто ты</code> · <code>топ</code>\n<code>стата</code> · <code>стата неделя</code>\n<code>стата месяц</code> · <code>стата вся</code> · <code>моя стата</code>\n<code>+</code> репутация\n"
             "<code>брак</code> · <code>развод</code>\n<code>обнять</code> · <code>поцеловать</code> · "
             "<code>погладить</code>\n<code>ударить</code> · <code>пожать руку</code>",
    "coins": page("💰 МОНЕТЫ И НАГРАДЫ", "Бонус доступен раз в сутки")
             + "\n<code>бонус</code> · <code>мешок</code> · <code>передать 50</code>\n"
               "<code>наградить текст</code> · <code>награды</code>",
    "set": page("⚙️ НАСТРОЙКА ЧАТА", "Только для админов")
           + "\n<code>панель</code>\n<code>+правила текст</code> · <code>правила</code>\n"
             "<code>+приветствие Привет, {name}</code>\n<code>приветствие</code> · <code>сброс приветствия</code>\n<code>+триггер слово = ответ</code>\n"
             "<code>-триггер слово</code> · <code>пинг</code>",
}

async def menu_kb(bot, current="main"):
    me = await bot.me()
    add = Btn(text="🚀 Добавить в группу", style="success",
              url=f"https://t.me/{me.username}?startgroup=1&admin=delete_messages+restrict_members+pin_messages")
    b = lambda t, p: Btn(text=f"• {t} •" if p == current else t, callback_data=f"menu:{p}", style="primary")
    rows = [[b("👮 Модерация", "mod"), b("🛡 Защита", "guard")],
            [b("🎭 Общение", "fun"), b("💰 Монеты", "coins")],
            [b("⚙️ Настройка", "set")]]
    if current != "main":
        rows.append([b("⬅️ Назад", "main")])
    return Kb(inline_keyboard=[[add]] + rows)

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
    key = c.data.split(":")[1]
    text, kb = PAGES[key], await menu_kb(bot, key)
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
    try:
        await bot.send_message(
            m.from_user.id, f"<b>⚙️ НАСТРОЙКИ: {html.escape(m.chat.title)}</b>\n━━━━━━━━━━━━━━\n"
                            "🟢 включено · 🔴 выключено", reply_markup=panel_kb(m.chat.id))
    except Exception:  # админ ещё не нажимал «Старт» в личке бота
        me = await bot.me()
        kb = Kb(inline_keyboard=[[Btn(text="Открыть бота", url=f"https://t.me/{me.username}?start=panel")]])
        return await m.reply("Нажмите «Старт» в личке бота и напишите «панель» здесь ещё раз.", reply_markup=kb)
    try:
        await m.delete()
    except Exception:
        pass  # нет права удалять сообщения

@dp.message(or_f(Command("admin"), F.text.lower() == "админ"), F.chat.type == "private", F.from_user.id == OWNER_ID)
async def admin(m: Message):
    await m.answer("👑 Панель владельца\nРассылка по чатам: рассылка текст\nВ личку пользователям: рассылка лс текст", reply_markup=ADMIN_KB)

@dp.message(or_f(Command("send"), F.text.regexp(r"(?i)^рассылка(\s|$)")), F.from_user.id == OWNER_ID)
async def send(m: Message, bot: Bot):
    x = re.match(r"\S+(?:\s+(лс)(?=\s|$))?\s*(.*)", m.text, re.S | re.I)
    private, text, source = bool(x[1]), x[2], m.reply_to_message
    if not text and not source:
        return await m.answer("Напишите: рассылка текст\nИли ответьте словом «рассылка» на фото, видео или пост.")
    sql = "SELECT user FROM seen" if private else "SELECT chat FROM chats"
    ok = bad = 0
    for (i,) in q(sql):
        try:
            if text:
                await bot.send_message(i, text, parse_mode=None)
            else:
                await bot.copy_message(i, m.chat.id, source.message_id)
            ok += 1
        except Exception:
            bad += 1
        await asyncio.sleep(0.05)
    await m.answer(f"📢 Доставлено: {ok}, ошибок: {bad}")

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
мут 30 мин, размут, варн, снять варн, кик, бан, разбан, повысить, понизить, снять админа, пин, анпин, -смс, -смс 100, дк
<b>Защита</b>: +/-антиспам, +/-антифлуд, +/-ссылки, +/-рп, +/-приветствие\n<b>Чат</b>: созвать всех, созвать админов, кто админ, панель, правила, +правила, +приветствие ({name}), +триггер слово = ответ, -триггер слово, репорт
<b>Общение</b>: кто я, топ, + (репутация), брак, развод, стата [день/неделя/месяц], моя стата, обнять, поцеловать, погладить, ударить, пожать руку"""

@dp.message(F.chat.type.in_({"group", "supergroup"}), F.new_chat_members)
async def joined(m: Message):
    q("INSERT OR IGNORE INTO chats(chat,title) VALUES(?,?)", m.chat.id, m.chat.title)
    c = chat_row(m.chat.id)
    for u in m.new_chat_members:
        if u.is_bot:
            continue
        touch(m.chat.id, u)
        if c["greet"]:
            tpl = html.escape(c["welcome"] or "🔔 Привет, {name}! Добро пожаловать в {chat}.")
            await m.answer(tpl.replace("{name}", link(m.chat.id, u.id))
                              .replace("{chat}", html.escape(m.chat.title or "чат")))

async def call(m, bot, everyone, reason):
    cid = m.chat.id
    if time.time() - call_cd.get((cid, everyone), 0) < 300:
        return await m.reply("Созывать можно раз в 5 минут.")
    call_cd[cid, everyone] = time.time()
    if everyone:
        people = q("SELECT user,name FROM users WHERE chat=? AND msgs>0 AND user!=? ORDER BY msgs DESC LIMIT 100",
                   cid, m.from_user.id)
    else:
        people = [(a.user.id, a.user.full_name) for a in await bot.get_chat_administrators(cid)
                  if not a.user.is_bot and not a.is_anonymous]
    if not people:
        return await m.reply("Пока некого созывать.")
    await m.answer(("📢 Общий сбор!" if everyone else "🚨 Админы, вас зовут!") + " " + html.escape(reason[:300]))
    for i in range(0, len(people), 5):  # Telegram уведомляет не больше 5 человек за сообщение
        await m.answer(", ".join(f'<a href="tg://user?id={uid}">{html.escape(n)}</a>'
                                 for uid, n in people[i:i + 5]))
        await asyncio.sleep(3)  # чтобы не упереться в лимиты Telegram

@dp.message(F.chat.type.in_({"group", "supergroup"}), F.left_chat_member)
async def left(m: Message):
    q("UPDATE users SET msgs=-1 WHERE chat=? AND user=?", m.chat.id, m.left_chat_member.id)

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
    if not m.edit_date:
        q("""INSERT INTO daily VALUES(?,?,?,1)
             ON CONFLICT(chat,user,day) DO UPDATE SET n=n+1""", cid, u.id, today())
    c = chat_row(cid)

    has_link = any(e.type in ("url", "text_link") for e in (m.entities or m.caption_entities or []))
    if c["links"] and has_link and await rank(bot, cid, u.id) == 0:
        return await m.delete()
    origin = getattr(m, "forward_origin", None)
    ad = (origin and origin.type == "channel") or re.search(r"(t\.me|telegram\.me)/", text)
    if c["spam"] and ad and await rank(bot, cid, u.id) == 0:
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
            return await m.answer(f"🔇 {link(cid, u.id)}: ⏱ флуд, мут 10 мин.", reply_markup=undo_kb("mute", u.id))
    if not raw:
        return
    if m.reply_to_message:
        gift = q("SELECT host,amount FROM gifts WHERE chat=? AND msg=? AND winner=? AND xid=''",
                 cid, m.reply_to_message.message_id, u.id)
        if gift:
            return await take_id(m, bot, *gift[0])

    x = re.match(r"(снять варн|размут|разбан|повысить|понизить|мут|варн|кик|бан)(?:\s+|$)(.*)", text, re.S)
    if x:
        # «бан» внутри обычной фразы не должен срабатывать
        rest = x[2]
        if not rest or rest.startswith("@") or rest[0].isdigit() or m.reply_to_message:
            return await moderate(m, bot, x[1], rest)

    x = re.match(r"дк(?:\s+(.+?)\s+([0-5]))?$", text)
    if x:
        if not x[1]:
            rows = "\n".join(f"{k}: <b>{(q('SELECT level FROM access WHERE chat=? AND cmd=?', cid, k) or [(v,)])[0][0]}</b>"
                             for k, v in ACCESS.items())
            return await m.answer(f"<b>🔐 ДОСТУП К КОМАНДАМ</b>\n<blockquote>{rows}</blockquote>\n"
                                  "Изменить: дк кто админ 5\n0 все · 1 модератор · 2 ст. модератор · 3 мл. админ · 4 ст. админ · 5 создатель")
        if await rank(bot, cid, u.id) < 4:
            return await m.reply("Менять доступ может только создатель.")
        cmd, level = ALIASES.get(x[1], x[1]), int(x[2])
        if cmd not in ACCESS:
            return await m.reply("Нет такой команды. Список: дк")
        if cmd in MODERATION:
            level = max(level, 1)  # наказывать всем подряд нельзя
        q("INSERT OR REPLACE INTO access VALUES(?,?,?)", cid, cmd, level)
        return await m.reply(f"🔐 «{cmd}»: доступ с ранга {level}.")

    key = gated(text)
    if key and await rank(bot, cid, u.id) < need(cid, key):
        return await m.reply(f"Нужен ранг «{RANKS[need(cid, key)]}» или выше.")
    if key in ("смс", "смс много"):
        parts = text.split()
        if len(parts) == 1:
            if not m.reply_to_message:
                return await m.reply("Ответьте на сообщение или напишите: -смс 10")
            ids = [m.reply_to_message.message_id, m.message_id]
        else:
            n = int(parts[1])
            if not 1 <= n <= 100:
                return await m.reply("Можно удалить от 1 до 100 сообщений.")
            ids = list(range(max(1, m.message_id - n), m.message_id + 1))  # вместе с самой командой
        for i in range(0, len(ids), 100):
            await bot.delete_messages(cid, ids[i:i + 100])
        return
    if key == "пин":
        if not m.reply_to_message:
            return await m.reply("Ответьте на сообщение, которое закрепить.")
        await bot.pin_chat_message(cid, m.reply_to_message.message_id)
        return await m.reply("📌 Закреплено.")
    if key == "анпин":
        r = m.reply_to_message
        await bot.unpin_chat_message(cid, message_id=r.message_id if r else None)
        return await m.reply("📍 Откреплено.")
    x = re.match(r"подарок(?:\s+(\d{1,6}))?(?:\s+(\d{1,2}:\d{2}|\d{1,4}))?$", text)
    if x:
        return await start_gift(m, bot, int(x[1] or 50), x[2])
    if text == "отмена подарка":
        if await rank(bot, cid, u.id) < 3:
            return await m.reply("Отменить могут только админы группы.")
        q("DELETE FROM gifts WHERE chat=? AND winner=0", cid)
        return await m.reply("Подарки отменены.")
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
            ranks[adm.user.id] = 5 if adm.status == "creator" else max(3, get(cid, adm.user.id, "rank"))
        for uid, name, r in q("SELECT user,name,rank FROM users WHERE chat=? AND rank>0", cid):
            if uid not in hidden:
                names.setdefault(uid, name)
                ranks.setdefault(uid, r)
        for uid in ADMINS - hidden:  # постоянные админы бота, если они состоят в чате
            try:
                member = await bot.get_chat_member(cid, uid)
            except Exception:
                continue
            if member.status not in ("left", "kicked"):
                names[uid] = member.user.full_name
                ranks[uid] = max(3, ranks.get(uid, 0))
        for uid, name in q(f"SELECT user,name FROM users WHERE chat=? AND msgs>0 AND user IN ({','.join('?' * len(ADMINS))})",
                              cid, *ADMINS):
            if uid not in hidden:
                names.setdefault(uid, name)
                ranks[uid] = max(3, ranks.get(uid, 0))
        for uid, name in q("SELECT u.user,u.name FROM users u JOIN bound b ON b.user=u.user "
                           "WHERE u.chat=? AND u.msgs>0", cid):
            if uid not in hidden:
                names.setdefault(uid, name)
                ranks[uid] = 5
        blocks = []
        for r in (5, 4, 3, 2, 1):
            people = [f'🏐 <a href="https://t.me/{get(cid, i, "username")}">{html.escape(names[i])}</a>'
                      if get(cid, i, "username") else f"🏐 {html.escape(names[i])}"
                      for i in ranks if ranks[i] == r]
            if people:
                blocks.append(f"{'⭐' * r} <b>{TITLES[r]}</b>\n" + "\n".join(people))
        return await m.answer("\n\n".join(blocks) or "Админы скрыты.", disable_web_page_preview=True)
    x = re.match(r"созвать\s+(всех|админов)(?:\s+(.*))?$", raw, re.I | re.S)
    if x:
        return await call(m, bot, x[1].lower() == "всех", x[2] or "")
    if text in ("моя стата", "моя статистика"):
        lines = []
        for label, days in (("Сегодня", 1), ("Неделя", 7), ("Месяц", 30), ("Всё время", 0)):
            lines.append(f"{label}: <b>{dict(stats(cid, days)).get(u.id, 0)}</b>")
        return await m.reply(f"📊 {link(cid, u.id)}\n━━━━━━━━━━━━━━\n<blockquote>" + "\n".join(lines) + "</blockquote>")
    x = re.match(r"(?:стата|статистика)(?:\s+(день|сегодня|сутки|неделя|неделю|месяц|вся))?$", text)
    if x:
        days = {"неделя": 7, "неделю": 7, "месяц": 30, "вся": 0}.get(x[1], 1)  # без периода: за сутки
        title = {0: "за всё время", 1: "за сутки", 7: "за неделю", 30: "за месяц"}[days]
        rows = stats(cid, days)
        num = lambda n: f"{n:,}".replace(",", " ")
        # tg://openmessage открывает профиль и никого не уведомляет
        top = "\n".join(f'{i}. <a href="tg://openmessage?user_id={uid}">{html.escape(str(get(cid, uid, "name"))[:40])}</a> — {num(n)}'
                        for i, (uid, n) in enumerate(rows[:30], 1))
        return await m.answer(
            f"<b>📊 Статистика по пользователям {title}</b>\n\n{top or 'Пока пусто.'}\n\n"
            f"💬 Всего сообщений: <b>{num(sum(n for _, n in rows))}</b>")
    x = re.match(r"(?:снять админа|разжаловать)(?:\s+(@\w+|\d{6,}))?$", text)
    if x:
        if await rank(bot, cid, u.id) < 4:
            return await m.reply("Снимать админов можно с ранга «Старший админ».")
        uid, _ = parse_target(m, x[1] or "")
        if not uid:
            return await m.reply("Ответьте на сообщение или напишите: снять админа @username")
        member = await bot.get_chat_member(cid, uid)
        lower = await rank(bot, cid, uid) < await rank(bot, cid, u.id)
        if uid in (u.id, OWNER_ID) or member.status == "creator" or not (lower or await boss(bot, cid, u.id)):
            return await m.reply("Этого участника снять нельзя.")
        put(cid, uid, "rank", 0)
        if member.status == "administrator":
            try:
                await bot.promote_chat_member(
                    cid, uid, can_manage_chat=False, can_delete_messages=False, can_restrict_members=False,
                    can_promote_members=False, can_change_info=False, can_invite_users=False,
                    can_pin_messages=False, can_manage_video_chats=False)
            except Exception:
                return await m.answer(
                    f"{link(cid, uid)}: ранг в боте снят. Права админа Telegram бот снять не может, "
                    "уберите их вручную в настройках группы.")
        return await m.answer(f"{link(cid, uid)} больше не админ.")
    x = re.match(r"([+-])\s*(анти[\s-]?спам|анти[\s-]?флуд|антиссылки|ссылки|рп|приветствие)$", text)
    if x:
        if await rank(bot, cid, u.id) < 3:
            return await m.reply("Только для админов.")
        sign, name = x[1], re.sub(r"[\s-]", "", x[2])
        col = {"антиспам": "spam", "антифлуд": "flood", "антиссылки": "links",
               "ссылки": "links", "рп": "rp", "приветствие": "greet"}[name]
        on = sign == "+"
        value = not on if name == "ссылки" else on  # «-ссылки» запрещает ссылки
        q(f"UPDATE chats SET {col}=? WHERE chat=?", int(value), cid)
        if name == "ссылки":
            return await m.reply("🟢 Ссылки разрешены." if on else "🔴 Ссылки запрещены.")
        return await m.reply(f"{'🟢' if on else '🔴'} {name.capitalize()}: {'вкл' if on else 'выкл'}.")
    if text == "сброс приветствия":
        if await rank(bot, cid, u.id) < 3:
            return await m.reply("Только для админов.")
        q("UPDATE chats SET welcome='' WHERE chat=?", cid)
        return await m.reply("Вернул стандартное приветствие.")
    if text == "приветствие":
        return await m.answer(html.escape(c["welcome"] or "🔔 Привет, {name}! Добро пожаловать в {chat}."))
    if text == "пинг":
        return await m.reply("Понг")
    if text in ("-чат", "+чат"):
        if await rank(bot, cid, u.id) < 3:
            return await m.reply("Только для админов.")
        opened = text == "+чат"
        await set_chat_open(bot, cid, opened)
        if opened:
            return await m.answer("🔓 Чат открыт.")
        return await m.answer("🔒 Чат закрыт.", reply_markup=undo_kb("open"))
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
        return await m.answer("✍️ " + (html.escape(c["rules"]) or "Правила не заданы."))
    x = re.match(r"\+(правила|приветствие)\s+(.+)", raw, re.S | re.I)
    if x:
        if await rank(bot, cid, u.id) < 3:
            return await m.reply("Только для админов.")
        col = "rules" if x[1].lower() == "правила" else "welcome"
        q(f"UPDATE chats SET {col}=? WHERE chat=?", x[2][:3000], cid)
        return await m.reply("Сохранено.")
    x = re.match(r"([+-])триггер\s+([^=]+)(?:=(.+))?", raw, re.S | re.I)
    if x:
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
    x = re.match(r"кто (я|ты)(?:\s+(@\w+|\d{6,}))?$", text)
    if x:
        uid = u.id
        if x[1] == "ты":
            uid, _ = parse_target(m, x[2] or "")
            if not uid:
                return await m.reply("Ответьте на сообщение или напишите: кто ты @username")
        spouse = get(cid, uid, "spouse")
        week = dict(stats(cid, 7)).get(uid, 0)
        awards = q("SELECT COUNT(*) FROM awards WHERE chat=? AND user=?", cid, uid)[0][0]
        return await m.reply(
            f"👤 {link(cid, uid)}\n━━━━━━━━━━━━━━\n<blockquote>"
            f"⭐ Ранг: {RANKS[await rank(bot, cid, uid)]}\n"
            f"💬 Сообщений: {max(get(cid, uid, 'msgs'), 0)} (за неделю: {week})\n"
            f"👍 Репутация: {get(cid, uid, 'rep')}\n💰 Монеты: {get(cid, uid, 'coins')}\n"
            f"🏅 Наград: {awards}\n⚠️ Варны: {get(cid, uid, 'warns')}\n"
            f"💍 Брак: {link(cid, spouse) if spouse else 'нет'}</blockquote>")
    if text == "топ":
        rows = q("SELECT user,msgs FROM users WHERE chat=? ORDER BY msgs DESC LIMIT 10", cid)
        return await m.answer("<b>🏆 ТОП АКТИВНЫХ</b>\n━━━━━━━━━━━━━━\n" + "\n".join(
            f"{['🥇', '🥈', '🥉'][i - 1] if i < 4 else f'{i}.'} {html.escape(get(cid, uid, 'name'))}: {n}" for i, (uid, n) in enumerate(rows, 1)))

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
            q("INSERT INTO awards VALUES(?,?,?)", cid, other.id, x[1][:100])
            return await m.answer(f"🏅 {link(cid, other.id)} получает награду.")
        if text == "+" and time.time() - rep_cd.get((cid, u.id), 0) > 60:
            rep_cd[cid, u.id] = time.time()
            put(cid, other.id, "rep", get(cid, other.id, "rep") + 1)
            return await m.answer(f"👍 Репутация {link(cid, other.id)}: {get(cid, other.id, 'rep')}")
        if c["rp"] and text in RP:
            return await m.answer(f"{link(cid, u.id)} {RP[text]} {link(cid, other.id)}")
        if text == "брак":
            if get(cid, u.id, "spouse") or get(cid, other.id, "spouse"):
                return await m.reply("Кто-то из вас уже в браке.")
            kb = Kb(inline_keyboard=[[Btn(text="💍 Да", style="success", callback_data="m:yes"),
                                      Btn(text="Нет", style="danger", callback_data="m:no")]])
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
    bot.session.middleware(premium)
    if os.getenv("PORT"):  # порт нужен только для Render Web Service
        app = web.Application()
        app.router.add_get("/", lambda r: web.Response(text="ok"))
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", int(os.environ["PORT"])).start()
    for row in q("SELECT chat,msg,amount,opens FROM gifts WHERE winner=0 AND opens>?", int(time.time())):
        plan_gift(bot, *row)  # таймеры после перезапуска
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
