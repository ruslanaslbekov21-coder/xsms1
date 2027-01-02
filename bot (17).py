import asyncio, html, os, random, re, sqlite3, time
from collections import defaultdict, deque

from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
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
CREATORS = {"xbank_admin", "xbankadmin", "adm1n_xbank"}  # создатели во всех чатах; ID запоминается при первой встрече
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
                         (r"(стата топ|топ)( (день|сутки|неделя|неделю|месяц|вся))?$", "топ")):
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

def nick_of(cid, uid):
    r = q("SELECT nick FROM persona WHERE chat=? AND user=?", cid, uid)
    return r[0][0] if r else ""

def link(cid, uid):
    return f'<a href="tg://user?id={uid}">{html.escape(str(nick_of(cid, uid) or get(cid, uid, "name") or uid))}</a>'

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
    if kind != "open":
        lift(cid, uid, kind)
    else:
        set_cfg(cid, "reopen", 0)
    await c.message.edit_text(f"{text}\nНажал(а): {html.escape(c.from_user.full_name)}")
    await c.answer("Готово")

# ---------- Игра «Подарок» ----------
def clock(ts):
    return time.strftime("%H:%M", time.gmtime(ts + 6 * 3600))  # Бишкек

BOT_LINK = "https://t.me/xBankkg_bot?start=ref_9220014250"

def gift_kb(opened=False):
    return Kb(inline_keyboard=[
        [Btn(text="🤖 Бот xBank", url=BOT_LINK)],
        [Btn(text="🎁 Забрать подарок" if opened else "⏳ Ждём открытия",
             style="success" if opened else "primary", callback_data="gift")]])

def left_text(sec):
    h, rest = divmod(max(0, int(sec)), 3600)
    return f"{h}:{rest // 60:02}:{rest % 60:02}" if h else f"{rest // 60:02}:{rest % 60:02}"

def gift_text(amount, opens):
    return (f"🎁 <b>Подарок {amount} сом на 1xBet</b>\n"
            f"⏳ Осталось: <b>{left_text(opens - time.time())}</b>\n"
            f"Откроется в {clock(opens)} (Бишкек). 18+")

async def open_gift(bot, chat, msg, amount, opens):
    pending = "SELECT 1 FROM gifts WHERE chat=? AND msg=? AND winner=0"
    while (rest := opens - time.time()) > 0:
        # реже вдали от открытия, чаще в конце: у Telegram есть лимит на правки
        step = 60 if rest > 600 else 10 if rest > 60 else 5
        await asyncio.sleep(min(rest, step))
        if not q(pending, chat, msg):
            return
        if opens - time.time() > 0:
            try:
                await bot.edit_message_text(gift_text(amount, opens), chat_id=chat, message_id=msg,
                                            reply_markup=gift_kb())
            except TelegramRetryAfter as e:
                await asyncio.sleep(min(e.retry_after, max(0, opens - time.time())))
            except Exception as e:
                print("Отсчёт:", repr(e))
    if not q(pending, chat, msg):
        return  # отменён или уже забран
    try:
        await bot.edit_message_text(
            f"🎁 <b>Подарок {amount} сом на 1xBet открыт!</b>\nКто нажмёт первым, тот забирает. 18+",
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
    sent = await m.answer(gift_text(amount, opens), reply_markup=gift_kb())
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

# ---------- Расширенные команды ----------
db.executescript("""
CREATE TABLE IF NOT EXISTS punish(id INTEGER PRIMARY KEY, chat INT, user INT, kind TEXT, reason TEXT,
 by INT, ts INT, until INT, active INT DEFAULT 1);
CREATE TABLE IF NOT EXISTS cfg(chat INT, key TEXT, val INT, PRIMARY KEY(chat,key));
CREATE TABLE IF NOT EXISTS persona(chat INT, user INT, nick TEXT DEFAULT '', title TEXT DEFAULT '',
 added_by INT DEFAULT 0, PRIMARY KEY(chat,user));
CREATE TABLE IF NOT EXISTS profile(user INTEGER PRIMARY KEY, about TEXT DEFAULT '', motto TEXT DEFAULT '',
 gender TEXT DEFAULT '', city TEXT DEFAULT '', bday TEXT DEFAULT '', reg INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS notes(chat INT, name TEXT, body TEXT, PRIMARY KEY(chat,name));
CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY, chat INT, user INT, msg INT, by INT, done INT DEFAULT 0);
""")
DEFAULTS = {"warn_ban": 0, "warn_period": 0, "mute_period": 3600, "ban_period": 0, "pause": 300, "reports": 0, "ads_ok": 0}
DUR = r"(?:\d{1,4}\s*(?:сек|с|минут|мин|м|часов|часа|час|ч|дней|дня|день|дн|д)|неделя|неделю|навсегда|остыть|\d{1,4}(?!\d))"
cancel_call, votes = set(), {}

def cfg(cid, key):
    r = q("SELECT val FROM cfg WHERE chat=? AND key=?", cid, key)
    return r[0][0] if r else DEFAULTS[key]

def set_cfg(cid, key, val):
    q("INSERT OR REPLACE INTO cfg VALUES(?,?,?)", cid, key, val)

def seconds(word):
    """Срок в секундах, 0 = навсегда."""
    if word == "навсегда":
        return 0
    if word == "остыть":
        return 900
    if word.startswith("недел"):
        return 7 * 86400
    x = re.match(r"(\d+)\s*(\w*)", word)
    unit = x[2] or "мин"
    mult = 1 if unit.startswith("с") else 60 if unit.startswith("м") else 3600 if unit.startswith("ч") else 86400
    return min(int(x[1]) * mult, 366 * 86400)

def span(sec):
    if not sec:
        return "навсегда"
    for size, name in ((86400, "дн"), (3600, "ч"), (60, "мин")):
        if sec % size == 0:
            return f"{sec // size} {name}"
    return f"{sec} сек"

def active(cid, kind, uid=None):
    sql = "SELECT id,user,reason,until FROM punish WHERE chat=? AND kind=? AND active=1 AND (until=0 OR until>?)"
    args = [cid, kind, int(time.time())]
    if uid:
        sql, args = sql + " AND user=?", args + [uid]
    return q(sql + " ORDER BY id", *args)

def add_punish(cid, uid, kind, reason, by, sec):
    q("INSERT INTO punish(chat,user,kind,reason,by,ts,until) VALUES(?,?,?,?,?,?,?)",
      cid, uid, kind, reason[:300], by, int(time.time()), int(time.time()) + sec if sec else 0)

def lift(cid, uid, kind):
    q("UPDATE punish SET active=0 WHERE chat=? AND user=? AND kind=?", cid, uid, kind)

def prof(uid, col, value=None):
    q("INSERT OR IGNORE INTO profile(user,reg) VALUES(?,?)", uid, int(time.time()))
    if value is None:
        return q(f"SELECT {col} FROM profile WHERE user=?", uid)[0][0]
    q(f"UPDATE profile SET {col}=? WHERE user=?", value, uid)

def persona(cid, uid, col, value=None):
    q("INSERT OR IGNORE INTO persona(chat,user) VALUES(?,?)", cid, uid)
    if value is None:
        return q(f"SELECT {col} FROM persona WHERE chat=? AND user=?", cid, uid)[0][0]
    q(f"UPDATE persona SET {col}=? WHERE chat=? AND user=?", value, cid, uid)

async def reopen(bot, cid, at):
    await asyncio.sleep(max(0, at - time.time()))
    if q("SELECT 1 FROM cfg WHERE chat=? AND key='reopen' AND val=?", cid, at):
        await set_chat_open(bot, cid, True)
        await bot.send_message(cid, "🔓 Чат открыт.")

def plan(coro):
    task = asyncio.create_task(coro)
    gift_tasks.add(task)
    task.add_done_callback(gift_tasks.discard)

async def punish_cmd(m, bot, cmd, target, sec, reason, quiet=False):
    cid, me = m.chat.id, m.from_user.id
    level = need(cid, cmd)
    mine = await rank(bot, cid, me)
    if mine < level:
        return await m.reply(f"Нужен ранг «{RANKS[level]}» или выше.")
    uid = target
    if uid == me or await rank(bot, cid, uid) >= mine:
        return await m.reply("Нельзя применить это к себе, равному или старшему.")
    who, note = link(cid, uid), f"\nПричина: {html.escape(reason)}" if reason else ""
    until = int(time.time()) + sec if sec else None
    if cmd == "бан":
        await bot.ban_chat_member(cid, uid, until_date=until)
        add_punish(cid, uid, "ban", reason, me, sec)
        return await m.answer(f"⛔ {who}: бан, {span(sec)}.{note}", reply_markup=undo_kb("ban", uid))
    if cmd == "мут":
        sec = max(sec, 60) if sec else 0
        await bot.restrict_chat_member(cid, uid, ChatPermissions(can_send_messages=False),
                                       until_date=int(time.time()) + sec if sec else None)
        lift(cid, uid, "mute")
        add_punish(cid, uid, "mute", reason, me, sec)
        return await m.answer(f"🔇 {who}: мут, {span(sec)}.{note}", reply_markup=undo_kb("mute", uid))
    if cmd == "кик":
        await bot.ban_chat_member(cid, uid)
        await bot.unban_chat_member(cid, uid)
        if quiet:
            return await m.delete()
        return await m.answer(f"👢 {who} исключён.{note}")
    add_punish(cid, uid, "warn", reason, me, sec)
    n, limit = len(active(cid, "warn", uid)), chat_row(cid)["warn_limit"]
    if n < limit:
        return await m.answer(f"⚠️ {who}: варн {n}/{limit}.{note}")
    ban = cfg(cid, "warn_ban")
    await bot.ban_chat_member(cid, uid, until_date=int(time.time()) + ban if ban else None)
    lift(cid, uid, "warn")
    add_punish(cid, uid, "ban", "лимит варнов", me, ban)
    await m.answer(f"⛔ {who}: {n}/{limit} варнов, бан {span(ban)}.", reply_markup=undo_kb("ban", uid))

def listing(cid, kind, title):
    rows = active(cid, kind)
    body = "\n".join(f"{i}. {link(cid, u)} — {span(max(60, (t - int(time.time())) // 60 * 60)) if t else 'навсегда'}"
                     + (f" · {html.escape(r)}" if r else "") for i, (_, u, r, t) in enumerate(rows[-30:], 1))
    return f"<b>{title}</b>\n{body or 'Пусто.'}"

async def gather(m, bot, title, people, reason=""):
    cid, me = m.chat.id, m.from_user.id
    left_s = call_cd.get((cid, me), 0) + cfg(cid, "pause") - time.time()
    if left_s > 0:
        return await m.reply(f"Следующий сбор через {int(left_s) + 1} сек.")
    if not people:
        return await m.reply("Пока некого созывать.")
    call_cd[cid, me] = time.time()
    cancel_call.discard(cid)
    await m.answer(f"📢 {title} {html.escape(reason[:300])}")
    for i in range(0, len(people), 5):
        if cid in cancel_call:
            return
        await m.answer(", ".join(f'<a href="tg://user?id={u}">{html.escape(str(n))}</a>' for u, n in people[i:i + 5]))
        await asyncio.sleep(3)

async def extra(m, bot, raw):
    """True, если сообщение оказалось одной из расширенных команд."""
    cid, u = m.chat.id, m.from_user
    head, _, body = raw.partition("\n")
    body, line = body.strip(), " ".join(head.lower().split())
    if line[:1] in ".!" and len(line) > 1:
        line, head = line[1:], head.strip()[1:]
    reply = m.reply_to_message
    other = reply.from_user.id if reply and reply.from_user and not reply.forum_topic_created else None
    if other:
        touch(cid, reply.from_user)

    async def say(text, **kw):
        await m.reply(text, **kw)
        return True

    async def allowed(level):
        if await rank(bot, cid, u.id) >= level:
            return True
        await m.reply(f"Нужен ранг «{RANKS[level]}» или выше.")
        return False

    def find(token):
        if not token:
            return other
        if token.startswith("@"):
            r = q("SELECT user FROM users WHERE chat=? AND username=?", cid, token[1:].lower())
            return r[0][0] if r else None
        return int(token)

    who_re = r"(?: (@\w+|\d{6,}))?"

    # --- наказания: лишний текст в первой строке = это не команда
    x = re.fullmatch(rf"(бан|чс|мут|кик|варн)( тихо)?{who_re}(?: ({DUR}))?", line)
    if x:
        cmd = "бан" if x[1] == "чс" else x[1]
        target = find(x[3])
        if not target:
            return await say("Ответьте на сообщение или укажите @ник / ID, которого бот уже видел.")
        key = {"бан": "ban_period", "мут": "mute_period", "варн": "warn_period"}.get(cmd)
        sec = seconds(x[4]) if x[4] else cfg(cid, key) if key else 0
        await punish_cmd(m, bot, cmd, target, sec, body, bool(x[2]))
        return True
    x = re.fullmatch(rf"(разбан|вернуть|размут|говори|-варн|снять варн|снять все варны|снять варны \d+|снять варн номер \d+){who_re}", line)
    if x:
        word, target = x[1], find(x[2])
        cmd = "разбан" if word in ("разбан", "вернуть") else "размут" if word in ("размут", "говори") else "снять варн"
        if not await allowed(need(cid, cmd)):
            return True
        if not target:
            return await say("Ответьте на сообщение или укажите @ник / ID.")
        if cmd == "разбан":
            await bot.unban_chat_member(cid, target, only_if_banned=True)
            lift(cid, target, "ban")
            return await say(f"✅ {link(cid, target)} разбанен.")
        if cmd == "размут":
            await bot.restrict_chat_member(cid, target, (await bot.get_chat(cid)).permissions)
            lift(cid, target, "mute")
            return await say(f"🔊 {link(cid, target)} снова может писать.")
        warns = active(cid, "warn", target)
        number = re.search(r"\d+", word)
        if word == "снять все варны":
            gone = warns
        elif number and "номер" in word:
            gone = warns[int(number[0]) - 1:int(number[0])] if int(number[0]) else []
        else:
            gone = warns[-int(number[0]):] if number and int(number[0]) else warns[-1:]
        for row in gone:
            q("UPDATE punish SET active=0 WHERE id=?", row[0])
        return await say(f"Снято варнов: {len(gone)}. Осталось: {len(warns) - len(gone)}.")
    x = re.fullmatch(rf"(варны|мои варны|причина|проверить мут){who_re}", line)
    if x:
        target = u.id if x[1] == "мои варны" else find(x[2]) or u.id
        if x[1] == "проверить мут":
            member = await bot.get_chat_member(cid, target)
            muted = member.status == "restricted" and not member.can_send_messages
            return await say(f"{link(cid, target)}: {'в муте' if muted else 'мута нет'}.")
        kinds = ("ban", "mute", "warn") if x[1] == "причина" else ("warn",)
        names = {"ban": "Бан", "mute": "Мут", "warn": "Варн"}
        rows = [f"{names[k]} {i}: {html.escape(r or 'без причины')}"
                for k in kinds for i, (_, _, r, _) in enumerate(active(cid, k, target), 1)]
        return await say(f"{link(cid, target)}\n" + ("\n".join(rows) or "Действующих наказаний нет."))
    lists = {"банлист": ("ban", "⛔ Банлист"), "муты": ("mute", "🔇 Муты"), "варнлист": ("warn", "⚠️ Варнлист")}
    if line in lists:
        if await allowed(1):
            await m.answer(listing(cid, *lists[line]))
        return True
    if line == "амнистия" and raw.startswith("!"):
        if await allowed(4):
            banned = {r[1] for r in active(cid, "ban")}
            for uid in banned:
                await bot.unban_chat_member(cid, uid, only_if_banned=True)
                lift(cid, uid, "ban")
                await asyncio.sleep(0.05)
            await m.answer(f"🕊 Амнистия: разбанено {len(banned)}.")
        return True
    x = re.fullmatch(rf"варны лимит (\d+)|(варны чс|варны период|мут период|бан период) ({DUR})", line)
    if x:
        if await allowed(3):
            if x[1]:
                q("UPDATE chats SET warn_limit=? WHERE chat=?", max(2, min(int(x[1]), 10)), cid)
            else:
                key = {"варны чс": "warn_ban", "варны период": "warn_period", "мут период": "mute_period",
                       "бан период": "ban_period"}[x[2]]
                set_cfg(cid, key, seconds(x[3]))
            await m.reply("Сохранено.")
        return True

    # --- чат и сообщения
    x = re.fullmatch(r"пург|очистить (\d+)", line)
    if x:
        if await allowed(need(cid, "смс много")):
            if x[1]:
                first = m.message_id - min(int(x[1]), 100)
            elif reply:
                first = max(reply.message_id, m.message_id - 300)
            else:
                return await say("Ответьте «пург» на первое удаляемое сообщение.")
            ids = list(range(max(1, first), m.message_id + 1))
            for i in range(0, len(ids), 100):
                await bot.delete_messages(cid, ids[i:i + 100])
        return True
    x = re.fullmatch(rf"-чат(?: ({DUR}))?|\+чат", line)
    if x:
        if await allowed(3):
            opened = line == "+чат"
            await set_chat_open(bot, cid, opened)
            sec = 0 if opened or not x[1] else seconds(x[1])
            at = int(time.time()) + sec if sec else 0
            set_cfg(cid, "reopen", at)
            if at:
                plan(reopen(bot, cid, at))
            if opened:
                await m.answer("🔓 Чат открыт.")
            else:
                await m.answer(f"🔒 Чат закрыт{' на ' + span(sec) if sec else ''}.", reply_markup=undo_kb("open"))
        return True
    if line in ("закреп", "пин", "открепить"):
        cmd = "анпин" if line == "открепить" else "пин"
        if await allowed(need(cid, cmd)):
            if cmd == "анпин":
                await bot.unpin_chat_message(cid, message_id=reply.message_id if reply else None)
                await m.reply("📍 Откреплено.")
            elif reply:
                await bot.pin_chat_message(cid, reply.message_id)
                await m.reply("📌 Закреплено.")
            else:
                await m.reply("Ответьте на сообщение, которое закрепить.")
        return True

    # --- жалобы и голосование
    if line in ("реп", "репорт") and other:
        q("INSERT INTO reports(chat,user,msg,by) VALUES(?,?,?,?)", cid, other, reply.message_id, u.id)
        rid = q("SELECT MAX(id) FROM reports")[0][0]
        b = lambda t, a, style=None: Btn(text=t, style=style, callback_data=f"rp:{a}:{rid}")
        kb = Kb(inline_keyboard=[[b("⛔ Бан", "ban", "danger"), b("🔇 Мут", "mute", "primary")],
                                 [b("🗑 Смс", "del"), b("✅ Проверено", "ok", "success")]])
        text = (f"🚨 Жалоба №{rid}\nЧат: {html.escape(m.chat.title or '')}\nНа: {link(cid, other)}\n"
                f"От: {link(cid, u.id)}")
        dest = cfg(cid, "reports")
        if dest:
            await bot.send_message(dest, text, reply_markup=kb)
            return await say("🚨 Жалоба отправлена админам.")
        admins = await bot.get_chat_administrators(cid)
        tags = "".join(f'<a href="tg://user?id={a.user.id}">\u200b</a>' for a in admins if not a.user.is_bot)
        await m.answer(text + tags, reply_markup=kb)
        return True
    if line == "репортлист":
        if await allowed(1):
            rows = q("SELECT id,user FROM reports WHERE chat=? AND done=0 ORDER BY id DESC LIMIT 20", cid)
            await m.answer("<b>🚨 Открытые жалобы</b>\n" +
                           ("\n".join(f"№{i}: {link(cid, x_)}" for i, x_ in rows) or "Пусто."))
        return True
    if line == "сброс репортов":
        if await allowed(3):
            q("UPDATE reports SET done=1 WHERE chat=?", cid)
            await m.reply("Жалобы очищены.")
        return True
    x = re.fullmatch(r"\+репорты сюда (-?\d+)", line)
    if x:
        if await allowed(3):
            dest = int(x[1])
            try:
                ok = await rank(bot, dest, u.id) >= 3
            except Exception:
                ok = False
            if not ok:
                return await say("Вы должны быть админом того чата, а бот должен в нём состоять.")
            set_cfg(cid, "reports", dest)
            await m.reply("Жалобы будут приходить туда.")
        return True
    if line == "гб" and other:
        if await rank(bot, cid, other):
            return await say("Голосовать можно только против обычного участника.")
        kb = Kb(inline_keyboard=[[Btn(text="⛔ За бан (0/5)", style="danger", callback_data="gb")]])
        sent = await m.answer(f"Голосование за бан {link(cid, other)}. Нужно 5 голосов.", reply_markup=kb)
        votes[cid, sent.message_id] = (other, set(), time.time() + 3600)
        return True

    # --- анкета
    x = re.fullmatch(rf"(ник|звание|описание|рег){who_re}", line)
    if x:
        target = find(x[2]) or u.id
        if x[1] == "рег":
            reg = prof(target, "reg")
            return await say(f"{link(cid, target)} в боте с {time.strftime('%d.%m.%Y', time.gmtime(reg))}.")
        value = prof(target, "about") if x[1] == "описание" else persona(cid, target, "nick" if x[1] == "ник" else "title")
        return await say(f"{link(cid, target)}: {html.escape(value) if value else 'не задано'}")
    x = re.fullmatch(r"(\+ник|\+звание|\+девиз|мой пол|мой город|мой др) (.+)", head.strip(), re.I)
    if x:
        key, value = x[1].lower(), x[2].strip()[:60]
        if key in ("+ник", "+звание"):
            persona(cid, u.id, "nick" if key == "+ник" else "title", value)
        elif key == "мой пол" and value.lower() not in ("м", "ж"):
            return await say("Напишите: мой пол м или мой пол ж")
        elif key == "мой др" and not re.fullmatch(r"(0?[1-9]|[12]\d|3[01])\.(0?[1-9]|1[0-2])", value):
            return await say("Формат: мой др 15.03")
        else:
            prof(u.id, {"+девиз": "motto", "мой пол": "gender", "мой город": "city", "мой др": "bday"}[key], value)
        return await say("Сохранено.")
    if line == "-ник":
        persona(cid, u.id, "nick", "")
        return await say("Ник убран.")
    if line == "ники":
        rows = q("SELECT user,nick FROM persona WHERE chat=? AND nick!='' LIMIT 40", cid)
        return await say("\n".join(f"{i}. {link(cid, x_)}" for i, (x_, _) in enumerate(rows, 1)) or "Ников нет.")
    if line == "сброс ников":
        if await allowed(3):
            q("UPDATE persona SET nick='' WHERE chat=?", cid)
            await m.reply("Ники сброшены.")
        return True
    x = re.fullmatch(r"назначить звание (.+?)(?: (@\w+|\d{6,}))?", head.strip(), re.I)
    if x:
        target = find(x[2].lower() if x[2] else None)
        if await allowed(3) and target:
            persona(cid, target, "title", x[1][:60])
            await m.reply(f"Звание назначено: {link(cid, target)}.")
        return True
    if line == "о себе":
        if body:
            prof(u.id, "about", body[:500])
            return await say("Сохранено.")
        return await say(html.escape(prof(u.id, "about")) or "Напишите «о себе», а с новой строки текст.")
    if line in ("кто добавил", "кто меня добавил"):
        target = u.id if line == "кто меня добавил" else other or u.id
        by = persona(cid, target, "added_by")
        return await say(f"{link(cid, target)} добавил(а): {link(cid, by)}" if by else "Неизвестно: вход по ссылке или раньше бота.")

    # --- заметки
    x = re.fullmatch(r"\+заметка (\S+)(?:\s+([\s\S]+))?", raw, re.I)
    if x:
        if await allowed(1):
            if not x[2]:
                return await say("Формат: +заметка имя текст")
            q("INSERT OR REPLACE INTO notes VALUES(?,?,?)", cid, x[1].lower(), x[2].strip()[:3000])
            await m.reply("Заметка сохранена.")
        return True
    x = re.fullmatch(r"-заметка (\S+)", line)
    if x:
        if await allowed(1):
            q("DELETE FROM notes WHERE chat=? AND name=?", cid, x[1])
            await m.reply("Удалено.")
        return True
    if line == "заметки":
        rows = q("SELECT name FROM notes WHERE chat=?", cid)
        return await say(" ".join("#" + html.escape(n) for (n,) in rows) or "Заметок нет.")
    if re.fullmatch(r"#\S+", line):
        r = q("SELECT body FROM notes WHERE chat=? AND name=?", cid, line[1:])
        return await say(html.escape(r[0][0])) if r else False

    # --- созыв
    everyone = "SELECT user,name FROM users WHERE chat=? AND msgs>0 AND user!=? ORDER BY msgs DESC LIMIT 100"
    if line == "общий сбор":
        if await allowed(need(cid, "созвать всех")):
            await gather(m, bot, "Общий сбор!", q(everyone, cid, u.id), body)
        return True
    if line == "отмена сбора":
        if await allowed(1):
            cancel_call.add(cid)
            await m.reply("Сбор остановлен.")
        return True
    x = re.fullmatch(rf"пауза сбора ({DUR}|выкл)", line)
    if x:
        if await allowed(3):
            set_cfg(cid, "pause", 0 if x[1] == "выкл" else seconds(x[1]))
            await m.reply("Пауза сохранена.")
        return True
    if line == "позвать молчунов":
        if await allowed(1):
            talked = {r[0] for r in stats(cid, 7)}
            await gather(m, bot, "Молчуны, отзовитесь!", [p for p in q(everyone, cid, u.id) if p[0] not in talked])
        return True
    if line == "созвать модеров":
        rows = q("SELECT user,name FROM users WHERE chat=? AND rank IN (1,2) AND msgs>=0", cid)
        await gather(m, bot, "Модераторы, вас зовут!", rows)
        return True
    if line.startswith("позвать @"):
        if await allowed(1):
            people = []
            for name in re.findall(r"@(\w+)", line)[:20]:
                r = q("SELECT user,name FROM users WHERE chat=? AND username=?", cid, name)
                people += r
            await gather(m, bot, "Вас зовут!", people)
        return True
    return False

@dp.callback_query(F.data.startswith("rp:"))
async def report_click(c: CallbackQuery, bot: Bot):
    _, action, rid = c.data.split(":")
    r = q("SELECT chat,user,msg,done FROM reports WHERE id=?", int(rid))
    if not r or r[0][3]:
        return await c.answer("Жалоба уже обработана.", show_alert=True)
    cid, uid, msg_id, _ = r[0]
    level = need(cid, {"ban": "бан", "mute": "мут", "del": "смс", "ok": "мут"}[action])
    mine = await rank(bot, cid, c.from_user.id)
    if mine < level or (action in ("ban", "mute") and await rank(bot, cid, uid) >= mine):
        return await c.answer("Не хватает ранга.", show_alert=True)
    if action == "ban":
        await bot.ban_chat_member(cid, uid)
        add_punish(cid, uid, "ban", f"жалоба №{rid}", c.from_user.id, 0)
    elif action == "mute":
        sec = cfg(cid, "mute_period")
        await bot.restrict_chat_member(cid, uid, ChatPermissions(can_send_messages=False),
                                       until_date=int(time.time()) + sec if sec else None)
        add_punish(cid, uid, "mute", f"жалоба №{rid}", c.from_user.id, sec)
    elif action == "del":
        await bot.delete_message(cid, msg_id)
    q("UPDATE reports SET done=1 WHERE id=?", int(rid))
    done = {"ban": "⛔ Забанен", "mute": "🔇 В муте", "del": "🗑 Сообщение удалено", "ok": "✅ Проверено"}[action]
    await c.message.edit_text(f"Жалоба №{rid}: {done}. Модератор: {html.escape(c.from_user.full_name)}")
    await c.answer("Готово")

@dp.callback_query(F.data == "gb")
async def vote_click(c: CallbackQuery, bot: Bot):
    cid, mid = c.message.chat.id, c.message.message_id
    if (cid, mid) not in votes or votes[cid, mid][2] < time.time():
        return await c.answer("Голосование закончено.", show_alert=True)
    uid, voters, _ = votes[cid, mid]
    if c.from_user.id == uid or get(cid, c.from_user.id, "msgs") < 1:
        return await c.answer("Вы не можете голосовать.", show_alert=True)
    voters.add(c.from_user.id)
    if len(voters) < 5:
        kb = Kb(inline_keyboard=[[Btn(text=f"⛔ За бан ({len(voters)}/5)", style="danger", callback_data="gb")]])
        try:
            await c.message.edit_reply_markup(reply_markup=kb)
        except Exception:
            pass
        return await c.answer("Голос принят")
    del votes[cid, mid]
    if await rank(bot, cid, uid) == 0:
        await bot.ban_chat_member(cid, uid)
        add_punish(cid, uid, "ban", "голосование", c.from_user.id, 0)
        await c.message.edit_text(f"⛔ {link(cid, uid)} забанен голосованием.", reply_markup=undo_kb("ban", uid))
    await c.answer("Готово")

# ---------- Авто-варн за рекламу ----------
ad_albums = set()

def is_ad(m):
    """Кнопка-ссылка, ссылка t.me (в том числе скрытая в тексте) или репост из канала."""
    markup = getattr(m, "reply_markup", None)
    if isinstance(markup, Kb) and any(b.url for row in markup.inline_keyboard for b in row):
        return True
    origin = getattr(m, "forward_origin", None)
    if origin and origin.type == "channel":
        return True
    links = [e.url or "" for e in (m.entities or m.caption_entities or []) if e.type == "text_link"]
    return bool(re.search(r"(t\.me|telegram\.me)/|tg://", " ".join([m.text or m.caption or ""] + links), re.I))

async def punish_ad(m, bot):
    cid, uid = m.chat.id, m.from_user.id
    await m.delete()
    album = getattr(m, "media_group_id", None)
    if album:  # за альбом один варн
        if (cid, album) in ad_albums:
            return
        ad_albums.add((cid, album))
    add_punish(cid, uid, "warn", "реклама", 0, cfg(cid, "warn_period"))
    n, limit = len(active(cid, "warn", uid)), chat_row(cid)["warn_limit"]
    if n < limit:
        return await m.answer(f"⚠️ {link(cid, uid)}: реклама удалена, варн {n}/{limit}.")
    ban = cfg(cid, "warn_ban")
    await bot.ban_chat_member(cid, uid, until_date=int(time.time()) + ban if ban else None)
    lift(cid, uid, "warn")
    add_punish(cid, uid, "ban", "реклама: лимит варнов", 0, ban)
    await m.answer(f"⛔ {link(cid, uid)}: {n}/{limit} варнов за рекламу, бан {span(ban)}.",
                   reply_markup=undo_kb("ban", uid))

# ---------- Сообщения в группе ----------
HELP2 = """<b>⛔ Наказания</b> (ответом, @ник или ID; срок 30м, 2ч, 1д, неделя, навсегда, остыть; причина с новой строки)
бан/чс · разбан/вернуть · причина · банлист · !амнистия
мут · размут/говори · муты · проверить мут · кик · кик тихо
варн · варны · мои варны · варнлист · -варн · снять варны N · снять варн номер N · снять все варны
варны лимит 3 · варны чс 1д · варны период 30д · мут период 1ч · бан период навсегда
-смс · пург · очистить 50 · -чат 1ч · +чат · закреп · открепить · .реп · гб
-реклама / +реклама — удаление и варн за рекламу
<b>👤 Анкета</b>
кто я · инфо · +ник · ник · -ник · ники · сброс ников · +звание · звание · назначить звание … @
о себе · описание · +девиз · мой пол м/ж · мой город · мой др 15.03 · кто добавил · рег
+заметка имя текст · -заметка имя · заметки · #имя
<b>📢 Созыв и жалобы</b>
общий сбор · отмена сбора · пауза сбора 1м · позвать молчунов · созвать модеров · !позвать @…
репортлист · сброс репортов · +репорты сюда ID"""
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
        if m.from_user and m.from_user.id != u.id:
            touch(m.chat.id, m.from_user)
            persona(m.chat.id, u.id, "added_by", m.from_user.id)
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

    if not cfg(cid, "ads_ok") and is_ad(m) and await rank(bot, cid, u.id) == 0:
        return await punish_ad(m, bot)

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
    prof(u.id, "reg")
    if await extra(m, bot, raw):
        return

    x = re.match(r"(повысить|понизить)(?:\s+|$)(.*)", text, re.S)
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
    if text in ("помощь", "команды"):
        await m.answer(HELP2)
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
    if text in ("+реклама", "-реклама"):
        if await rank(bot, cid, u.id) < 3:
            return await m.reply("Только для админов.")
        set_cfg(cid, "ads_ok", int(text == "+реклама"))
        return await m.reply("🟢 Реклама разрешена." if text == "+реклама" else "🔴 Реклама: удаление и варн.")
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
    x = re.match(r"(?:кто (я|ты)|инфо)(?:\s+(@\w+|\d{6,}))?$", text)
    if x:
        uid = u.id
        if x[1] != "я" and (x[1] or x[2] or m.reply_to_message):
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
            f"🏅 Наград: {awards}\n⚠️ Варны: {len(active(cid, 'warn', uid))}\n"
            f"💍 Брак: {link(cid, spouse) if spouse else 'нет'}"
            + "".join(f"\n{label}: {html.escape(str(v))}" for label, v in (
                ("🎖 Звание", persona(cid, uid, "title")), ("💬 Девиз", prof(uid, "motto")),
                ("🚻 Пол", prof(uid, "gender")), ("🏙 Город", prof(uid, "city")), ("🎂 ДР", prof(uid, "bday"))) if v)
            + "</blockquote>")
    x = re.fullmatch(r"(?:стата топ|топ)(?: (день|сутки|неделя|неделю|месяц|вся))?", text)
    if x:
        days = {"день": 1, "сутки": 1, "неделя": 7, "неделю": 7, "месяц": 30}.get(x[1], 0)
        title = {0: "за всё время", 1: "за сутки", 7: "за неделю", 30: "за месяц"}[days]
        rows = stats(cid, days)[:10]
        places = ["🥇", "🥈", "🥉"]
        top = "\n".join(
            f'{places[i] if i < 3 else f"{i + 1}."} <a href="tg://openmessage?user_id={uid}">'
            f'{html.escape(str(nick_of(cid, uid) or get(cid, uid, "name"))[:40])}</a> — {format(n, ",").replace(",", " ")}'
            if i >= 0 else "" for i, (uid, n) in enumerate(rows))
        return await m.answer(f"<b>🏆 Топ активных {title}</b>\n\n{top or 'Пока пусто.'}")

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
    for chat, at in q("SELECT chat,val FROM cfg WHERE key='reopen' AND val>0"):
        plan(reopen(bot, chat, at))
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
