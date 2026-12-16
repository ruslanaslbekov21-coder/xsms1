"""
bot.py — часть 2 из 2: меню, покупка/аренда, пополнение, админ-панель, подписка.
Запуск: python bot.py   (настройки, тексты и БД лежат в core.py)
"""
import asyncio

from aiogram import BaseMiddleware, Bot, Dispatcher, F
from aiogram.exceptions import (TelegramBadRequest, TelegramForbiddenError,
                                TelegramRetryAfter)
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (CallbackQuery, InlineKeyboardButton as IB,
                           InlineKeyboardMarkup, KeyboardButton, LabeledPrice,
                           Message, PreCheckoutQuery, ReplyKeyboardMarkup)

import core
from core import (
    ADMIN_ID, ADMIN_USERNAME, BOT_TOKEN, CHANNEL, CODE_TIMEOUT,
    CURRENCY, PER_PAGE, STAR_RATE, T, add_balance,
    all_langs, balance, charge, db, ensure_user, is_configured,
    price_of, provider, t,
)

# ───────────────────────── Интерфейс ─────────────────────────
dp = Dispatcher()


def main_kb(uid: int) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(resize_keyboard=True, keyboard=[
        [KeyboardButton(text=t(uid, "buy")), KeyboardButton(text=t(uid, "rent"))],
        [KeyboardButton(text=t(uid, "profile")), KeyboardButton(text=t(uid, "info"))],
    ])




LANG_KB = InlineKeyboardMarkup(inline_keyboard=[[
    IB(text="🇷🇺 Русский", callback_data="lang:ru"),
    IB(text="🇰🇬 Кыргызча", callback_data="lang:ky")]])


@dp.message(CommandStart())
@dp.message(Command("lang"))
async def start(m: Message, state: FSMContext):
    await state.clear()
    ensure_user(m.from_user.id)
    await m.answer(T["ru"]["choose_lang"], reply_markup=LANG_KB)


@dp.callback_query(F.data.startswith("lang:"))
async def set_lang(c: CallbackQuery):
    ensure_user(c.from_user.id)
    db.execute("UPDATE users SET lang=? WHERE id=?", (c.data.split(":")[1], c.from_user.id))
    db.commit()
    await c.message.delete()
    await c.message.answer(t(c.from_user.id, "welcome"), reply_markup=main_kb(c.from_user.id))
    await c.answer()


# ---- список стран с сортировкой и пагинацией ----
async def show_countries(target, uid: int, mode: str, sort: str, page: int):
    items = await provider.countries(mode)
    key = {"n": lambda x: x["name"], "p": lambda x: x["price"],
           "c": lambda x: -x["count"]}[sort]
    items.sort(key=key)
    pages = max(1, -(-len(items) // PER_PAGE))
    page = max(0, min(page, pages - 1))
    chunk = items[page * PER_PAGE:(page + 1) * PER_PAGE]

    pcs = t(uid, "pcs")
    rows = [[IB(text=f'{i["flag"]} {i["name"]} · {price_of(i["price"])} {CURRENCY} · '
                     f'{i["count"]} {pcs}',
                callback_data=f'k:{mode}:{i["code"]}')] for i in chunk]
    rows.append([IB(text=t(uid, "by_name"), callback_data=f"c:{mode}:n:0"),
                 IB(text=t(uid, "by_pop"), callback_data=f"c:{mode}:c:0"),
                 IB(text=t(uid, "by_price"), callback_data=f"c:{mode}:p:0")])
    rows.append([IB(text="«", callback_data=f"c:{mode}:{sort}:0"),
                 IB(text="‹", callback_data=f"c:{mode}:{sort}:{page - 1}"),
                 IB(text=f"{page + 1} / {pages}", callback_data="noop"),
                 IB(text="›", callback_data=f"c:{mode}:{sort}:{page + 1}"),
                 IB(text="»", callback_data=f"c:{mode}:{sort}:{pages - 1}")])
    kb = InlineKeyboardMarkup(inline_keyboard=rows)
    text = t(uid, "countries" if mode == "buy" else "countries_rent")
    if isinstance(target, Message):
        await target.answer(text, reply_markup=kb)
    else:
        await target.message.edit_text(text, reply_markup=kb)


@dp.message(F.text.in_(all_langs("buy")))
async def buy_menu(m: Message, state: FSMContext):
    await state.clear()
    if not is_configured():
        return await m.answer(t(m.from_user.id, "maintenance"))
    await show_countries(m, m.from_user.id, "buy", "n", 0)


@dp.message(F.text.in_(all_langs("rent")))
async def rent_menu(m: Message, state: FSMContext):
    await state.clear()
    if not is_configured():
        return await m.answer(t(m.from_user.id, "maintenance"))
    await show_countries(m, m.from_user.id, "rent", "n", 0)


@dp.callback_query(F.data.startswith("c:"))
async def cb_page(c: CallbackQuery):
    if not is_configured():
        return await c.answer(t(c.from_user.id, "maintenance"), show_alert=True)
    _, mode, sort, page = c.data.split(":")
    await show_countries(c, c.from_user.id, mode, sort, int(page))
    await c.answer()


@dp.callback_query(F.data == "noop")
async def cb_noop(c: CallbackQuery):
    await c.answer()


# ---- выбор сервиса / срока ----
@dp.callback_query(F.data.startswith("k:"))
async def cb_country(c: CallbackQuery):
    uid = c.from_user.id
    if not is_configured():
        return await c.answer(t(uid, "maintenance"), show_alert=True)
    _, mode, cc = c.data.split(":")
    items = await provider.services(mode, cc)
    pcs = t(uid, "pcs")
    rows = [[IB(text=f'{i["name"]} · {price_of(i["price"])} {CURRENCY} · {i["count"]} {pcs}',
                callback_data=f'b:{mode}:{cc}:{i["code"]}')] for i in items]
    rows.append([IB(text=t(uid, "back"), callback_data=f"c:{mode}:n:0")])
    await c.message.edit_text(t(uid, "services" if mode == "buy" else "terms"),
                              reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await c.answer()


# ---- покупка ----
@dp.callback_query(F.data.startswith("b:"))
async def cb_buy(c: CallbackQuery):
    _, mode, cc, svc = c.data.split(":")
    uid = c.from_user.id
    if not is_configured():  # поставщик не подключён
        return await c.answer(t(uid, "maintenance"), show_alert=True)
    info = next((i for i in await provider.services(mode, cc) if i["code"] == svc), None)
    if not info:
        return await c.answer(t(uid, "unavailable"), show_alert=True)
    price = price_of(info["price"])
    if not charge(uid, price):
        return await c.answer(t(uid, "no_funds", price=price), show_alert=True)
    try:
        res = await provider.buy(mode, cc, svc)
    except Exception:
        add_balance(uid, price)
        return await c.answer(t(uid, "prov_err"), show_alert=True)

    cur = db.execute(
        "INSERT INTO orders(user_id,mode,country,service,number,provider_id,price,status) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (uid, mode, cc, svc, res["number"], res["id"], price, "wait"))
    db.commit()
    oid = cur.lastrowid

    if mode == "buy":
        await c.message.edit_text(
            t(uid, "wait_sms", number=res["number"]), parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                IB(text=t(uid, "cancel"), callback_data=f"x:{oid}")]]))
        asyncio.create_task(wait_code(c.bot, uid, oid))
    else:
        await c.message.edit_text(
            t(uid, "rented", number=res["number"], term=info["name"]), parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                IB(text=t(uid, "check_sms"), callback_data=f"r:{oid}")]]))
    await c.answer()


async def wait_code(bot: Bot, uid: int, oid: int):
    pid, number = db.execute("SELECT provider_id, number FROM orders WHERE id=?",
                             (oid,)).fetchone()
    waited = 0
    while waited < CODE_TIMEOUT:
        await asyncio.sleep(5)
        waited += 5
        status = db.execute("SELECT status FROM orders WHERE id=?", (oid,)).fetchone()[0]
        if status != "wait":  # отменён вручную
            return
        code = await provider.get_code(pid)
        if code:
            db.execute("UPDATE orders SET status='done' WHERE id=?", (oid,))
            db.commit()
            return await bot.send_message(uid, t(uid, "code", number=number, code=code),
                                          parse_mode="Markdown")
    await refund(oid, bot, uid, "timeout")


async def refund(oid: int, bot: Bot, uid: int, key: str):
    row = db.execute("SELECT provider_id, price FROM orders WHERE id=? AND status='wait'",
                     (oid,)).fetchone()
    if not row:
        return
    db.execute("UPDATE orders SET status='cancel' WHERE id=?", (oid,))
    db.commit()
    await provider.cancel(row[0])
    add_balance(uid, row[1])
    await bot.send_message(uid, t(uid, key))


@dp.callback_query(F.data.startswith("x:"))
async def cb_cancel(c: CallbackQuery):
    oid = int(c.data.split(":")[1])
    owner = db.execute("SELECT user_id FROM orders WHERE id=?", (oid,)).fetchone()
    if owner and owner[0] == c.from_user.id:
        await refund(oid, c.bot, c.from_user.id, "cancelled")
    await c.answer()


@dp.callback_query(F.data.startswith("r:"))
async def cb_rent_check(c: CallbackQuery):
    uid = c.from_user.id
    pid = db.execute("SELECT provider_id FROM orders WHERE id=? AND user_id=?",
                     (int(c.data.split(":")[1]), uid)).fetchone()
    code = await provider.get_code(pid[0]) if pid else None
    await c.answer(t(uid, "last_code", code=code) if code else t(uid, "no_sms"),
                   show_alert=True)


# ---- профиль / инфо ----
@dp.message(F.text.in_(all_langs("profile")))
async def profile(m: Message, state: FSMContext):
    await state.clear()
    uid = m.from_user.id
    n = db.execute("SELECT COUNT(*) FROM orders WHERE user_id=?", (uid,)).fetchone()[0]
    await m.answer(t(uid, "profile_text", id=uid, bal=balance(uid), n=n),
                   parse_mode="Markdown",
                   reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                       IB(text=t(uid, "topup"), callback_data="topup")]]))


@dp.message(F.text.in_(all_langs("info")))
async def info(m: Message, state: FSMContext):
    await state.clear()
    await m.answer(t(m.from_user.id, "info_text"))


# ---- пополнение: Telegram Stars или через админа ----
class Topup(StatesGroup):
    stars = State()


STAR_PRESETS = (50, 100, 250, 500)


@dp.callback_query(F.data == "topup")
async def cb_topup(c: CallbackQuery):
    uid = c.from_user.id
    if not is_configured() and uid != ADMIN_ID:  # не принимаем деньги, пока нет поставщика
        return await c.answer(t(uid, "maintenance"), show_alert=True)
    await c.message.answer(t(uid, "choose_method"), reply_markup=InlineKeyboardMarkup(
        inline_keyboard=[[IB(text=t(uid, "stars_btn"), callback_data="tu:stars")],
                         [IB(text=t(uid, "admin_btn"), callback_data="tu:admin")]]))
    await c.answer()


@dp.callback_query(F.data == "tu:stars")
async def cb_stars(c: CallbackQuery, state: FSMContext):
    await state.set_state(Topup.stars)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [IB(text=f"⭐ {n}", callback_data=f"ts:{n}") for n in STAR_PRESETS]])
    await c.message.answer(t(c.from_user.id, "ask_stars", rate=STAR_RATE), reply_markup=kb)
    await c.answer()


async def send_invoice(bot: Bot, uid: int, stars: int):
    amount = round(stars * STAR_RATE, 2)
    await bot.send_invoice(
        chat_id=uid, title=t(uid, "inv_title"),
        description=t(uid, "inv_desc", amount=amount),
        payload=f"topup:{uid}:{stars}", currency="XTR", provider_token="",
        prices=[LabeledPrice(label=t(uid, "inv_title"), amount=stars)])


@dp.callback_query(F.data.startswith("ts:"))
async def cb_preset(c: CallbackQuery, state: FSMContext):
    await state.clear()
    await send_invoice(c.bot, c.from_user.id, int(c.data.split(":")[1]))
    await c.answer()


@dp.message(Topup.stars, F.text)
async def got_stars(m: Message, state: FSMContext):
    try:
        stars = int(m.text.strip())
        assert 1 <= stars <= 10000
    except (ValueError, AssertionError):
        return await m.answer(t(m.from_user.id, "bad_stars"))
    await state.clear()
    await send_invoice(m.bot, m.from_user.id, stars)


@dp.callback_query(F.data == "tu:admin")
async def cb_admin_topup(c: CallbackQuery):
    uid = c.from_user.id
    await c.message.answer(t(uid, "admin_text", admin=ADMIN_USERNAME, id=uid))
    await c.answer()


@dp.pre_checkout_query()
async def pre_checkout(q: PreCheckoutQuery):
    await q.answer(ok=True)


@dp.message(F.successful_payment)
async def stars_paid(m: Message):
    p = m.successful_payment
    uid = m.from_user.id
    if db.execute("SELECT 1 FROM payments WHERE charge_id=?",
                  (p.telegram_payment_charge_id,)).fetchone():
        return  # уже зачислено
    amount = round(p.total_amount * STAR_RATE, 2)
    db.execute("INSERT INTO payments(user_id, stars, amount, charge_id) VALUES(?,?,?,?)",
               (uid, p.total_amount, amount, p.telegram_payment_charge_id))
    db.commit()
    add_balance(uid, amount)
    await m.answer(t(uid, "approved", amount=amount))
    who = f"@{m.from_user.username}" if m.from_user.username else m.from_user.full_name
    try:  # уведомление админу об оплате
        await m.bot.send_message(
            ADMIN_ID,
            f"⭐ Новая оплата\n{LINE}\n👤 {who} ({uid})\n"
            f"⭐ Stars: {p.total_amount}\n💰 Зачислено: {amount} {CURRENCY}\n"
            f"🧾 ID платежа: {p.telegram_payment_charge_id}\n"
            f"Возврат: /refundstars {p.telegram_payment_charge_id}")
    except Exception as e:
        print(f"[notify] не удалось отправить уведомление админу: {e}")


@dp.message(Command("paysupport"))
async def paysupport(m: Message):
    await m.answer(t(m.from_user.id, "admin_text", admin=ADMIN_USERNAME, id=m.from_user.id))


@dp.message(Command("refundstars"))
async def refundstars(m: Message):
    """Админ: /refundstars <charge_id> — вернуть Stars и снять сумму с баланса."""
    if m.from_user.id != ADMIN_ID:
        return
    parts = m.text.split()
    row = None
    if len(parts) == 2:
        row = db.execute("SELECT user_id, amount FROM payments WHERE charge_id=? AND refunded=0",
                         (parts[1],)).fetchone()
    if not row:
        return await m.answer("Формат: /refundstars <charge_id> (платёж не найден или уже возвращён)")
    await m.bot.refund_star_payment(user_id=row[0], telegram_payment_charge_id=parts[1])
    db.execute("UPDATE payments SET refunded=1 WHERE charge_id=?", (parts[1],))
    db.execute("UPDATE users SET balance=MAX(0, balance-?) WHERE id=?", (row[1], row[0]))
    db.commit()
    await m.answer("Возврат выполнен")


@dp.message(Command("addbalance"))
async def addbalance(m: Message):
    if m.from_user.id != ADMIN_ID:
        return
    try:
        _, uid, amount = m.text.split()
        add_balance(int(uid), float(amount))
        await m.answer("Готово")
    except ValueError:
        await m.answer("Формат: /addbalance <user_id> <сумма>")


# ───────────────────────── Админ-панель (/admin) ─────────────────────────
ADM = F.from_user.id == ADMIN_ID
LINE = "━━━━━━━━━━━━━━"


class Adm(StatesGroup):
    broadcast = State()
    balance = State()
    find = State()
    markup = State()


def q1(sql: str, *args):
    return db.execute(sql, args).fetchone()[0] or 0


def panel_text() -> str:
    return f"🛠 Админ-панель\n{LINE}\nВыберите действие:"


def panel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [IB(text="📊 Статистика", callback_data="adm:stats"),
         IB(text="📢 Рассылка", callback_data="adm:bc")],
        [IB(text="💰 Баланс", callback_data="adm:bal"),
         IB(text="🔎 Пользователь", callback_data="adm:find")],
        [IB(text="⚙️ Наценка", callback_data="adm:mk")],
    ])


BACK = InlineKeyboardMarkup(inline_keyboard=[[IB(text="◂ В панель", callback_data="adm:home")]])


async def safe_edit(c: CallbackQuery, text: str, kb: InlineKeyboardMarkup):
    try:
        await c.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        pass  # «сообщение не изменено» при повторном нажатии


@dp.message(Command("admin"), ADM)
async def admin_cmd(m: Message, state: FSMContext):
    await state.clear()
    await m.answer(panel_text(), reply_markup=panel_kb())


@dp.callback_query(F.data == "adm:home", ADM)
async def adm_home(c: CallbackQuery, state: FSMContext):
    await state.clear()
    await safe_edit(c, panel_text(), panel_kb())
    await c.answer()


# ---- статистика ----
@dp.callback_query(F.data == "adm:stats", ADM)
async def adm_stats(c: CallbackQuery):
    revenue = q1("SELECT SUM(price) FROM orders WHERE status='done' "
                 "OR (mode='rent' AND status!='cancel')")
    text = (
        f"📊 Статистика\n{LINE}\n"
        f"👥 Пользователей: {q1('SELECT COUNT(*) FROM users')}\n"
        f"💰 Сумма на балансах: {q1('SELECT SUM(balance) FROM users'):.2f} {CURRENCY}\n\n"
        f"📞 Покупок выполнено: {q1('SELECT COUNT(*) FROM orders WHERE status=?', 'done')}\n"
        f"⏳ Ждут код: {q1('SELECT COUNT(*) FROM orders WHERE mode=? AND status=?', 'buy', 'wait')}\n"
        f"↩️ Отменено: {q1('SELECT COUNT(*) FROM orders WHERE status=?', 'cancel')}\n"
        f"📅 Аренд: {q1('SELECT COUNT(*) FROM orders WHERE mode=?', 'rent')}\n"
        f"💵 Оборот: {revenue:.2f} {CURRENCY}\n\n"
        f"⭐ Получено Stars: {q1('SELECT SUM(stars) FROM payments WHERE refunded=0')}\n"
        f"⚙️ Наценка: ×{core.MARKUP}"
    )
    await safe_edit(c, text, BACK)
    await c.answer()


# ---- рассылка ----
@dp.callback_query(F.data == "adm:bc", ADM)
async def adm_bc(c: CallbackQuery, state: FSMContext):
    await state.set_state(Adm.broadcast)
    await safe_edit(c, f"📢 Рассылка\n{LINE}\nПришлите сообщение для рассылки: "
                       "текст, фото или видео с подписью.", BACK)
    await c.answer()


@dp.message(Adm.broadcast, ADM)
async def adm_bc_preview(m: Message, state: FSMContext):
    await state.update_data(mid=m.message_id)
    await state.set_state(None)  # данные остаются до подтверждения
    n = q1("SELECT COUNT(*) FROM users")
    await m.answer(
        f"📢 Отправить это сообщение {n} пользователям?",
        reply_to_message_id=m.message_id,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            IB(text="✅ Отправить всем", callback_data="adm:bcgo"),
            IB(text="✖️ Отмена", callback_data="adm:home")]]))


@dp.callback_query(F.data == "adm:bcgo", ADM)
async def adm_bc_go(c: CallbackQuery, state: FSMContext):
    mid = (await state.get_data()).get("mid")
    await state.clear()
    if not mid:
        return await c.answer("Сообщение не найдено, начните заново", show_alert=True)
    await safe_edit(c, "⏳ Рассылка идёт…", BACK)
    asyncio.create_task(run_broadcast(c.bot, c.message.chat.id, mid, c.message))
    await c.answer()


async def run_broadcast(bot: Bot, src_chat: int, mid: int, status: Message):
    ids = [r[0] for r in db.execute("SELECT id FROM users")]
    ok = blocked = failed = 0
    for uid in ids:
        for attempt in range(2):
            try:
                await bot.copy_message(uid, src_chat, mid)
                ok += 1
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after)
                continue  # одна повторная попытка
            except TelegramForbiddenError:
                blocked += 1
            except Exception:
                failed += 1
            break
        await asyncio.sleep(0.05)  # ~20 сообщений/сек, в пределах лимитов Telegram
    await status.edit_text(
        f"📢 Рассылка завершена\n{LINE}\n✅ Доставлено: {ok}\n"
        f"🚫 Заблокировали бота: {blocked}\n⚠️ Ошибок: {failed}", reply_markup=BACK)


# ---- баланс пользователя ----
@dp.callback_query(F.data == "adm:bal", ADM)
async def adm_bal(c: CallbackQuery, state: FSMContext):
    await state.set_state(Adm.balance)
    await safe_edit(c, f"💰 Баланс\n{LINE}\nОтправьте: ID сумма\nНапример: 123456789 200\n"
                       "Отрицательная сумма списывает.", BACK)
    await c.answer()


@dp.message(Adm.balance, ADM, F.text)
async def adm_bal_do(m: Message, state: FSMContext):
    try:
        uid_s, amt_s = m.text.split()
        uid, amt = int(uid_s), round(float(amt_s.replace(",", ".")), 2)
    except ValueError:
        return await m.answer("Формат: ID сумма, например 123456789 200", reply_markup=BACK)
    if not db.execute("SELECT 1 FROM users WHERE id=?", (uid,)).fetchone():
        return await m.answer("Пользователь не найден (он должен был запустить бота).",
                              reply_markup=BACK)
    add_balance(uid, amt)
    await state.clear()
    if amt > 0:
        try:
            await m.bot.send_message(uid, t(uid, "approved", amount=amt))
        except Exception:
            pass
    await m.answer(f"✅ Готово. Новый баланс {uid}: {balance(uid):.2f} {CURRENCY}",
                   reply_markup=BACK)


# ---- поиск пользователя ----
@dp.callback_query(F.data == "adm:find", ADM)
async def adm_find(c: CallbackQuery, state: FSMContext):
    await state.set_state(Adm.find)
    await safe_edit(c, f"🔎 Пользователь\n{LINE}\nОтправьте Telegram ID:", BACK)
    await c.answer()


@dp.message(Adm.find, ADM, F.text)
async def adm_find_do(m: Message, state: FSMContext):
    try:
        uid = int(m.text.strip())
    except ValueError:
        return await m.answer("Нужен числовой ID", reply_markup=BACK)
    row = db.execute("SELECT balance, lang FROM users WHERE id=?", (uid,)).fetchone()
    if not row:
        return await m.answer("Не найден", reply_markup=BACK)
    await state.clear()
    n = q1("SELECT COUNT(*) FROM orders WHERE user_id=?", uid)
    spent = q1("SELECT SUM(price) FROM orders WHERE user_id=? AND status!='cancel'", uid)
    stars = q1("SELECT SUM(stars) FROM payments WHERE user_id=? AND refunded=0", uid)
    await m.answer(f"🔎 Пользователь {uid}\n{LINE}\n💰 Баланс: {row[0]:.2f} {CURRENCY}\n"
                   f"🌐 Язык: {row[1]}\n📦 Заказов: {n}\n💸 Потрачено: {spent:.2f} {CURRENCY}\n"
                   f"⭐ Пополнено Stars: {stars}", reply_markup=BACK)


# ---- наценка ----
@dp.callback_query(F.data == "adm:mk", ADM)
async def adm_mk(c: CallbackQuery, state: FSMContext):
    await state.set_state(Adm.markup)
    await safe_edit(c, f"⚙️ Наценка\n{LINE}\nСейчас: ×{core.MARKUP}\n"
                       "Отправьте новое число, например 1.7", BACK)
    await c.answer()


@dp.message(Adm.markup, ADM, F.text)
async def adm_mk_do(m: Message, state: FSMContext):
    try:
        val = float(m.text.replace(",", "."))
        assert 1.0 <= val <= 10.0
    except (ValueError, AssertionError):
        return await m.answer("Число от 1 до 10, например 1.7", reply_markup=BACK)
    core.MARKUP = val
    db.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('markup', ?)", (str(val),))
    db.commit()
    await state.clear()
    await m.answer(f"✅ Наценка теперь ×{core.MARKUP}", reply_markup=BACK)


# ───────────────────── Обязательная подписка на канал ─────────────────────
class SubscribeMiddleware(BaseMiddleware):
    """Пускает в бота только подписчиков CHANNEL. Админ и оплата Stars не блокируются."""

    async def __call__(self, handler, event, data):
        user = event.from_user
        if not CHANNEL or user is None or user.id == ADMIN_ID:
            return await handler(event, data)
        if isinstance(event, Message) and event.successful_payment:
            return await handler(event, data)  # зачисление оплаты не должно блокироваться
        if isinstance(event, CallbackQuery) and event.data == "sub:check":
            return await handler(event, data)
        bot: Bot = data["bot"]
        if await is_subscribed(bot, user.id):
            return await handler(event, data)
        if isinstance(event, CallbackQuery):
            await event.answer()
            target = event.message
        else:
            target = event
        await target.answer(t(user.id, "sub_text"), reply_markup=sub_kb(user.id))


async def is_subscribed(bot: Bot, uid: int) -> bool:
    try:
        m = await bot.get_chat_member(CHANNEL, uid)
    except Exception as e:  # бот не админ канала / неверное имя канала
        print(f"[subscribe] не удалось проверить подписку: {e}")
        return True  # не блокируем всех из-за ошибки настройки
    return m.status in ("creator", "administrator", "member") or \
        (m.status == "restricted" and getattr(m, "is_member", False))


def sub_kb(uid: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [IB(text=t(uid, "sub_btn"), url=f"https://t.me/{CHANNEL.lstrip('@')}")],
        [IB(text=t(uid, "sub_check"), callback_data="sub:check")]])


@dp.callback_query(F.data == "sub:check")
async def cb_sub_check(c: CallbackQuery):
    uid = c.from_user.id
    if not await is_subscribed(c.bot, uid):
        return await c.answer(t(uid, "sub_fail"), show_alert=True)
    try:
        await c.message.delete()
    except TelegramBadRequest:
        pass
    await c.message.answer(t(uid, "welcome"), reply_markup=main_kb(uid))
    await c.answer()


dp.message.outer_middleware(SubscribeMiddleware())
dp.callback_query.outer_middleware(SubscribeMiddleware())


async def main():
    await dp.start_polling(Bot(BOT_TOKEN))


if __name__ == "__main__":
    asyncio.run(main())
      
