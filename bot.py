"""
bot.py — часть 2 из 2: меню, покупка номеров, пополнение, админ-панель, подписка.
Запуск: python bot.py   (настройки, тексты, БД и поставщик лежат в core.py)
"""
import asyncio
import html
import logging
import os
import time

from aiohttp import web
from aiogram import BaseMiddleware, Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (CallbackQuery, InlineKeyboardButton as IB, InlineKeyboardMarkup,
                           KeyboardButton, LabeledPrice, Message, PreCheckoutQuery,
                           ReplyKeyboardMarkup)

import core
from core import (ADMIN_ID, BOT_TOKEN, CHANNEL, CODE_TIMEOUT, CURRENCY, LINE,
                  PER_PAGE, POLL_INTERVAL, STAR_RATE, SVC_PER_PAGE, ProviderError, add_balance,
                  all_langs, balance, charge, db, ensure_user, is_configured, price_of,
                  provider, t)

logging.basicConfig(level=logging.INFO)
dp = Dispatcher()
_tasks: set[asyncio.Task] = set()
_last_alert: dict[str, float] = {}


# ───────────────────────── Вспомогательное ─────────────────────────
def main_kb(uid: int) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(resize_keyboard=True, keyboard=[
        [KeyboardButton(text=t(uid, "buy")), KeyboardButton(text=t(uid, "rent"))],
        [KeyboardButton(text=t(uid, "profile")), KeyboardButton(text=t(uid, "info"))],
    ])


async def respond(target, text: str, kb: InlineKeyboardMarkup | None = None):
    """Новое сообщение для Message, правка текущего — для CallbackQuery."""
    if isinstance(target, Message):
        await target.answer(text, reply_markup=kb)
    else:
        try:
            await target.message.edit_text(text, reply_markup=kb)
        except TelegramBadRequest:
            pass  # «сообщение не изменено»


def spawn(coro):
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def alert_admin(bot: Bot, key: str, text: str):
    """Предупреждение админу об ошибке поставщика (не чаще раза в 10 минут)."""
    if time.time() - _last_alert.get(key, 0) < 600:
        return
    _last_alert[key] = time.time()
    try:
        await bot.send_message(ADMIN_ID, "⚠️ " + html.escape(text))
    except Exception:
        pass


async def provider_failed(bot: Bot, err: Exception):
    code = getattr(err, "code", repr(err))
    if code == "NO_NUMBERS":
        return  # обычная ситуация, админа не беспокоим
    hints = {"BAD_KEY": "Неверный ключ API поставщика (PROVIDER_API_KEY).",
             "NO_BALANCE": "На аккаунте поставщика не хватает денег. Пополните баланс Greedy SMS.",
             "BANNED": "Аккаунт у поставщика заблокирован."}
    detail = getattr(err, "message", "")
    await alert_admin(bot, str(code),
                      f"{hints.get(code, 'Ошибка поставщика')} Код: {code}. {detail}".strip())


def pager(prefix: str, page: int, pages: int) -> list[IB]:
    return [IB(text="«", callback_data=f"{prefix}:0"),
            IB(text="‹", callback_data=f"{prefix}:{max(page - 1, 0)}"),
            IB(text=f"{page + 1}/{pages}", callback_data="noop"),
            IB(text="›", callback_data=f"{prefix}:{min(page + 1, pages - 1)}"),
            IB(text="»", callback_data=f"{prefix}:{pages - 1}")]


# ───────────────────────── Старт и язык ─────────────────────────
LANG_KB = InlineKeyboardMarkup(inline_keyboard=[[
    IB(text="🇷🇺 Русский", callback_data="lang:ru"),
    IB(text="🇰🇬 Кыргызча", callback_data="lang:ky")]])


@dp.message(CommandStart())
@dp.message(Command("lang"))
async def start(m: Message, state: FSMContext):
    await state.clear()
    ensure_user(m.from_user.id)
    await m.answer(core.T["ru"]["choose_lang"], reply_markup=LANG_KB)


@dp.callback_query(F.data.startswith("lang:"))
async def set_lang(c: CallbackQuery):
    ensure_user(c.from_user.id)
    db.execute("UPDATE users SET lang=? WHERE id=?", (c.data.split(":")[1], c.from_user.id))
    db.commit()
    try:
        await c.message.delete()
    except TelegramBadRequest:
        pass
    await c.message.answer(t(c.from_user.id, "welcome"), reply_markup=main_kb(c.from_user.id))
    await c.answer()


@dp.callback_query(F.data == "noop")
async def cb_noop(c: CallbackQuery):
    await c.answer()


# ───────────────────────── Покупка: сервис → страна → подтверждение ─────────────────────────
class Search(StatesGroup):
    query = State()


async def show_services(target, uid: int, page: int = 0, query: str | None = None):
    try:
        items = await provider.services()
    except Exception as e:
        await provider_failed(target.bot, e)
        return await respond(target, t(uid, "maintenance"))

    if query:
        q = query.lower().strip()
        chunk = [s for s in items if q in s["name"].lower() or q == s["code"]][:12]
        pages, page = 1, 0
        head = t(uid, "search_results", q=html.escape(query)) if chunk else t(uid, "search_none")
    else:
        pages = max(1, -(-len(items) // SVC_PER_PAGE))
        page = max(0, min(page, pages - 1))
        chunk = items[page * SVC_PER_PAGE:(page + 1) * SVC_PER_PAGE]
        head = t(uid, "pick_service", bal=f"{balance(uid):.2f}", page=page + 1, pages=pages)

    rows = [[IB(text=s["name"][:22], callback_data=f"se:{s['code']}:n:0") for s in chunk[i:i + 2]]
            for i in range(0, len(chunk), 2)]
    if not query:
        rows.append(pager("sv", page, pages))
    rows.append([IB(text=t(uid, "search_btn"), callback_data="ssearch")])
    if query:
        rows.append([IB(text=t(uid, "back"), callback_data="sv:0")])
    await respond(target, head, InlineKeyboardMarkup(inline_keyboard=rows))


@dp.message(F.text.in_(all_langs("buy")))
async def buy_menu(m: Message, state: FSMContext):
    await state.clear()
    if not is_configured():
        return await m.answer(t(m.from_user.id, "maintenance"))
    await show_services(m, m.from_user.id)


@dp.message(F.text.in_(all_langs("rent")))
async def rent_menu(m: Message, state: FSMContext):
    await state.clear()
    await m.answer(t(m.from_user.id, "rent_soon"))


@dp.callback_query(F.data.startswith("sv:"))
async def cb_services(c: CallbackQuery, state: FSMContext):
    await state.clear()
    await show_services(c, c.from_user.id, int(c.data.split(":")[1]))
    await c.answer()


@dp.callback_query(F.data == "ssearch")
async def cb_search(c: CallbackQuery, state: FSMContext):
    await state.set_state(Search.query)
    await c.message.answer(t(c.from_user.id, "search_ask"))
    await c.answer()


@dp.message(Search.query, F.text)
async def got_query(m: Message, state: FSMContext):
    await state.clear()
    await show_services(m, m.from_user.id, query=m.text)


async def show_countries(c: CallbackQuery, svc: str, sort: str, page: int):
    uid = c.from_user.id
    try:
        items = await provider.countries(svc)
        sname = await provider.service_name(svc)
    except Exception as e:
        await provider_failed(c.bot, e)
        return await respond(c, t(uid, "maintenance"))

    back = [IB(text=t(uid, "back"), callback_data="sv:0")]
    if not items:
        return await respond(c, t(uid, "no_countries"), InlineKeyboardMarkup(inline_keyboard=[back]))
    key = {"n": lambda x: x["name"], "p": lambda x: x["price"], "c": lambda x: -x["count"]}[sort]
    items.sort(key=key)
    pages = max(1, -(-len(items) // PER_PAGE))
    page = max(0, min(page, pages - 1))
    pcs = t(uid, "pcs")
    rows = [[IB(text=f'{i["flag"]} {i["name"]} · {price_of(i["price"])} {CURRENCY} · {i["count"]} {pcs}',
                callback_data=f'cf:{svc}:{i["code"]}')]
            for i in items[page * PER_PAGE:(page + 1) * PER_PAGE]]
    sorts = (("n", "by_name"), ("c", "by_pop"), ("p", "by_price"))
    rows.append([IB(text=("✓ " if s == sort else "") + t(uid, k), callback_data=f"se:{svc}:{s}:0")
                 for s, k in sorts])
    rows.append(pager(f"se:{svc}:{sort}", page, pages))
    rows.append(back)
    await respond(c, t(uid, "pick_country", service=html.escape(sname), page=page + 1, pages=pages),
                  InlineKeyboardMarkup(inline_keyboard=rows))


@dp.callback_query(F.data.startswith("se:"))
async def cb_service(c: CallbackQuery):
    if not is_configured():
        return await c.answer(t(c.from_user.id, "maintenance"), show_alert=True)
    _, svc, sort, page = c.data.split(":")
    await show_countries(c, svc, sort, int(page))
    await c.answer()


@dp.callback_query(F.data.startswith("cf:"))
async def cb_confirm(c: CallbackQuery):
    uid = c.from_user.id
    _, svc, cc = c.data.split(":")
    try:
        item = next((i for i in await provider.countries(svc) if i["code"] == cc), None)
        sname = await provider.service_name(svc)
    except Exception as e:
        await provider_failed(c.bot, e)
        return await c.answer(t(uid, "maintenance"), show_alert=True)
    if not item:
        return await c.answer(t(uid, "unavailable"), show_alert=True)
    price = price_of(item["price"])
    text = t(uid, "confirm", service=html.escape(sname),
             country=f'{item["flag"]} {html.escape(item["name"])}',
             price=price, bal=f"{balance(uid):.2f}")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [IB(text=t(uid, "buy_btn", price=price), callback_data=f"bu:{svc}:{cc}")],
        [IB(text=t(uid, "back"), callback_data=f"se:{svc}:n:0")]])
    await respond(c, text, kb)
    await c.answer()


@dp.callback_query(F.data.startswith("bu:"))
async def cb_buy(c: CallbackQuery):
    uid = c.from_user.id
    _, svc, cc = c.data.split(":")
    if not is_configured():
        return await c.answer(t(uid, "maintenance"), show_alert=True)
    try:
        item = next((i for i in await provider.countries(svc) if i["code"] == cc), None)
        sname = await provider.service_name(svc)
    except Exception as e:
        await provider_failed(c.bot, e)
        return await c.answer(t(uid, "prov_err"), show_alert=True)
    if not item:
        return await c.answer(t(uid, "unavailable"), show_alert=True)

    price = price_of(item["price"])
    if not charge(uid, price):
        return await c.answer(t(uid, "no_funds", price=price, bal=f"{balance(uid):.2f}"),
                              show_alert=True)
    try:
        res = await provider.buy(svc, cc)
    except Exception as e:
        add_balance(uid, price)  # ничего не купили: возвращаем деньги
        await provider_failed(c.bot, e)
        key = "no_numbers" if getattr(e, "code", "") == "NO_NUMBERS" else "prov_err"
        return await c.answer(t(uid, key), show_alert=True)

    cur = db.execute(
        "INSERT INTO orders(user_id,mode,country,service,number,provider_id,price,status,created,msg_id)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
        (uid, "buy", cc, svc, res["number"], res["id"], price, "wait", time.time(),
         c.message.message_id))
    db.commit()
    oid = cur.lastrowid
    await respond(c, t(uid, "wait_sms", number=html.escape(res["number"]), service=html.escape(sname),
                       country=f'{item["flag"]} {html.escape(item["name"])}', price=price),
                  InlineKeyboardMarkup(inline_keyboard=[[
                      IB(text=t(uid, "cancel"), callback_data=f"x:{oid}")]]))
    spawn(wait_code(c.bot, uid, oid))
    await c.answer()


async def drop_keyboard(bot: Bot, uid: int, msg_id: int | None):
    if msg_id:
        try:
            await bot.edit_message_reply_markup(chat_id=uid, message_id=msg_id, reply_markup=None)
        except Exception:
            pass


async def wait_code(bot: Bot, uid: int, oid: int):
    row = db.execute("SELECT provider_id, number, created, msg_id FROM orders WHERE id=?",
                     (oid,)).fetchone()
    if not row:
        return
    pid, number, created, msg_id = row
    deadline = (created or time.time()) + CODE_TIMEOUT
    while time.time() < deadline:
        await asyncio.sleep(POLL_INTERVAL)
        status = db.execute("SELECT status FROM orders WHERE id=?", (oid,)).fetchone()[0]
        if status != "wait":
            return  # отменён вручную
        try:
            code = await provider.get_code(pid)
        except ProviderError as e:
            if e.code == "STATUS_CANCEL":
                break  # заказ закрыт у поставщика
            continue
        except Exception:
            continue  # сетевой сбой — пробуем ещё
        if code:
            cur = db.execute("UPDATE orders SET status='done' WHERE id=? AND status='wait'", (oid,))
            db.commit()
            if cur.rowcount != 1:
                return
            try:
                await provider.finish(pid)
            except Exception:
                pass
            await drop_keyboard(bot, uid, msg_id)
            return await bot.send_message(uid, t(uid, "code", number=html.escape(number),
                                                 code=html.escape(code)))
    await refund(oid, bot, uid, "timeout")


async def refund(oid: int, bot: Bot, uid: int, key: str, skip_cancel: bool = False) -> bool:
    """Возврат денег за ожидающий заказ. Возвращает True, если вернули."""
    cur = db.execute("UPDATE orders SET status='cancel' WHERE id=? AND status='wait'", (oid,))
    db.commit()
    if cur.rowcount != 1:
        return False
    pid, price, msg_id = db.execute("SELECT provider_id, price, msg_id FROM orders WHERE id=?",
                                    (oid,)).fetchone()
    if not skip_cancel:
        try:
            await provider.cancel(pid)
        except Exception as e:
            logging.warning("cancel at provider failed: %r", e)
    add_balance(uid, price)
    await drop_keyboard(bot, uid, msg_id)
    await bot.send_message(uid, t(uid, key))
    return True


@dp.callback_query(F.data.startswith("x:"))
async def cb_cancel(c: CallbackQuery):
    uid = c.from_user.id
    oid = int(c.data.split(":")[1])
    row = db.execute("SELECT user_id, provider_id, status FROM orders WHERE id=?", (oid,)).fetchone()
    if not row or row[0] != uid or row[2] != "wait":
        return await c.answer()
    try:
        await provider.cancel(row[1])
    except ProviderError as e:
        if e.code in ("CONFLICT", "RATE_LIMIT") or e.code.startswith("EARLY_CANCEL"):
            return await c.answer(t(uid, "cancel_early"), show_alert=True)
    except Exception:
        pass
    await refund(oid, c.bot, uid, "cancelled", skip_cancel=True)
    await c.answer()


async def resume_orders(bot: Bot):
    """После перезапуска бота продолжаем ждать коды по незавершённым заказам."""
    for oid, uid in db.execute("SELECT id, user_id FROM orders WHERE status='wait' AND mode='buy'").fetchall():
        spawn(wait_code(bot, uid, oid))


# ───────────────────────── Профиль / информация ─────────────────────────
@dp.message(F.text.in_(all_langs("profile")))
async def profile(m: Message, state: FSMContext):
    await state.clear()
    uid = m.from_user.id
    n = db.execute("SELECT COUNT(*) FROM orders WHERE user_id=?", (uid,)).fetchone()[0]
    await m.answer(t(uid, "profile_text", id=uid, bal=balance(uid), n=n),
                   reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                       IB(text=t(uid, "topup"), callback_data="topup")]]))


@dp.message(F.text.in_(all_langs("info")))
async def info(m: Message, state: FSMContext):
    await state.clear()
    await m.answer(t(m.from_user.id, "info_text"))


# ───────────────────────── Пополнение: Telegram Stars или через админа ─────────────────────────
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
    await c.message.answer(t(uid, "admin_text", id=uid))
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
            f"⭐ <b>Новая оплата</b>\n{LINE}\n👤 {html.escape(who)} (<code>{uid}</code>)\n"
            f"⭐ Stars: {p.total_amount}\n💰 Зачислено: {amount} {CURRENCY}\n"
            f"🧾 <code>{html.escape(p.telegram_payment_charge_id)}</code>\n"
            f"Возврат: /refundstars <code>{html.escape(p.telegram_payment_charge_id)}</code>")
    except Exception as e:
        logging.warning("не удалось уведомить админа об оплате: %r", e)


@dp.message(Command("paysupport"))
async def paysupport(m: Message):
    await m.answer(t(m.from_user.id, "admin_text", id=m.from_user.id))


@dp.message(Command("refundstars"))
async def refundstars(m: Message):
    """Админ: /refundstars charge_id — вернуть Stars и снять сумму с баланса."""
    if m.from_user.id != ADMIN_ID:
        return
    parts = m.text.split()
    row = None
    if len(parts) == 2:
        row = db.execute("SELECT user_id, amount FROM payments WHERE charge_id=? AND refunded=0",
                         (parts[1],)).fetchone()
    if not row:
        return await m.answer("Формат: /refundstars charge_id (платёж не найден или уже возвращён)")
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
        await m.answer("Формат: /addbalance user_id сумма")


# ───────────────────────── Админ-панель (/admin) ─────────────────────────
ADM = F.from_user.id == ADMIN_ID


class Adm(StatesGroup):
    broadcast = State()
    balance = State()
    find = State()
    markup = State()


def q1(sql: str, *args):
    return db.execute(sql, args).fetchone()[0] or 0


def panel_text() -> str:
    return f"🛠 <b>Админ-панель</b>\n{LINE}\nВыберите действие:"


def panel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [IB(text="📊 Статистика", callback_data="adm:stats"),
         IB(text="📢 Рассылка", callback_data="adm:bc")],
        [IB(text="💰 Баланс", callback_data="adm:bal"),
         IB(text="🔎 Пользователь", callback_data="adm:find")],
        [IB(text="⚙️ Наценка", callback_data="adm:mk")],
    ])


BACK = InlineKeyboardMarkup(inline_keyboard=[[IB(text="◂ В панель", callback_data="adm:home")]])


@dp.message(Command("admin"), ADM)
async def admin_cmd(m: Message, state: FSMContext):
    await state.clear()
    await m.answer(panel_text(), reply_markup=panel_kb())


@dp.callback_query(F.data == "adm:home", ADM)
async def adm_home(c: CallbackQuery, state: FSMContext):
    await state.clear()
    await respond(c, panel_text(), panel_kb())
    await c.answer()


@dp.message(Command("apicheck"), ADM)
async def apicheck(m: Message):
    """Быстрая проверка связи с поставщиком номеров."""
    if not is_configured():
        return await m.answer("⚠️ PROVIDER_API_KEY не задан.")
    out = ["🔌 <b>Проверка API поставщика</b>"]
    for title, call in (("💰 Баланс у поставщика", lambda: provider.balance()),
                        ("💬 Сервисов в списке", lambda: provider.services()),
                        ("🌍 Стран для Telegram", lambda: provider.countries("tg"))):
        try:
            res = await call()
            out.append(f"{title}: {res if isinstance(res, float) else len(res)}")
        except Exception as e:
            out.append(f"❌ {title}: {html.escape(getattr(e, 'code', repr(e)))} "
                       f"{html.escape(getattr(e, 'message', ''))}".strip())
    err = getattr(provider, "catalog_error", None)
    if err:
        out.append(f"⚠️ Справочник сервисов не загрузился: {html.escape(err)}")
    await m.answer("\n".join(out))


@dp.callback_query(F.data == "adm:stats", ADM)
async def adm_stats(c: CallbackQuery):
    revenue = q1("SELECT SUM(price) FROM orders WHERE status='done'")
    try:
        prov_bal = f"{await provider.balance():.2f} {CURRENCY}" if is_configured() else "—"
    except Exception:
        prov_bal = "ошибка API"
    text = (
        f"📊 <b>Статистика</b>\n{LINE}\n"
        f"👥 Пользователей: {q1('SELECT COUNT(*) FROM users')}\n"
        f"💰 Сумма на балансах: {q1('SELECT SUM(balance) FROM users'):.2f} {CURRENCY}\n"
        f"🏦 Баланс у поставщика: {prov_bal}\n\n"
        f"📞 Выполнено: {q1('SELECT COUNT(*) FROM orders WHERE status=?', 'done')}\n"
        f"⏳ Ждут код: {q1('SELECT COUNT(*) FROM orders WHERE status=?', 'wait')}\n"
        f"↩️ Отменено: {q1('SELECT COUNT(*) FROM orders WHERE status=?', 'cancel')}\n"
        f"💵 Оборот: {revenue:.2f} {CURRENCY}\n\n"
        f"⭐ Получено Stars: {q1('SELECT SUM(stars) FROM payments WHERE refunded=0')}\n"
        f"⚙️ Наценка: ×{core.MARKUP}"
    )
    await respond(c, text, BACK)
    await c.answer()


# ---- рассылка ----
@dp.callback_query(F.data == "adm:bc", ADM)
async def adm_bc(c: CallbackQuery, state: FSMContext):
    await state.set_state(Adm.broadcast)
    await respond(c, f"📢 <b>Рассылка</b>\n{LINE}\nПришлите сообщение для рассылки: "
                     "текст, фото или видео с подписью.", BACK)
    await c.answer()


@dp.message(Adm.broadcast, ADM)
async def adm_bc_preview(m: Message, state: FSMContext):
    await state.update_data(mid=m.message_id)
    await state.set_state(None)  # данные остаются до подтверждения
    n = q1("SELECT COUNT(*) FROM users")
    await m.answer(f"📢 Отправить это сообщение {n} пользователям?",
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
    await respond(c, "⏳ Рассылка идёт…", BACK)
    spawn(run_broadcast(c.bot, c.message.chat.id, mid, c.message))
    await c.answer()


async def run_broadcast(bot: Bot, src_chat: int, mid: int, status: Message):
    ids = [r[0] for r in db.execute("SELECT id FROM users")]
    ok = blocked = failed = 0
    for uid in ids:
        for _ in range(2):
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
    await status.edit_text(f"📢 <b>Рассылка завершена</b>\n{LINE}\n✅ Доставлено: {ok}\n"
                           f"🚫 Заблокировали бота: {blocked}\n⚠️ Ошибок: {failed}", reply_markup=BACK)


# ---- баланс пользователя ----
@dp.callback_query(F.data == "adm:bal", ADM)
async def adm_bal(c: CallbackQuery, state: FSMContext):
    await state.set_state(Adm.balance)
    await respond(c, f"💰 <b>Баланс</b>\n{LINE}\nОтправьте: ID сумма\nНапример: 123456789 200\n"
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
    await m.answer(f"✅ Готово. Новый баланс {uid}: {balance(uid):.2f} {CURRENCY}", reply_markup=BACK)


# ---- поиск пользователя ----
@dp.callback_query(F.data == "adm:find", ADM)
async def adm_find(c: CallbackQuery, state: FSMContext):
    await state.set_state(Adm.find)
    await respond(c, f"🔎 <b>Пользователь</b>\n{LINE}\nОтправьте Telegram ID:", BACK)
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
    spent = q1("SELECT SUM(price) FROM orders WHERE user_id=? AND status='done'", uid)
    stars = q1("SELECT SUM(stars) FROM payments WHERE user_id=? AND refunded=0", uid)
    await m.answer(f"🔎 <b>Пользователь</b> <code>{uid}</code>\n{LINE}\n"
                   f"💰 Баланс: {row[0]:.2f} {CURRENCY}\n🌐 Язык: {row[1]}\n📦 Заказов: {n}\n"
                   f"💸 Потрачено: {spent:.2f} {CURRENCY}\n⭐ Пополнено Stars: {stars}",
                   reply_markup=BACK)


# ---- наценка ----
@dp.callback_query(F.data == "adm:mk", ADM)
async def adm_mk(c: CallbackQuery, state: FSMContext):
    await state.set_state(Adm.markup)
    await respond(c, f"⚙️ <b>Наценка</b>\n{LINE}\nСейчас: ×{core.MARKUP}\n"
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
        logging.warning("[subscribe] не удалось проверить подписку: %r", e)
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


# ───────────────────────── Запуск ─────────────────────────
async def start_health_server():
    """Для Render Web Service: открываем порт PORT и отвечаем «ok» (для проверки и пингера)."""
    port = os.getenv("PORT")
    if not port:
        return None  # Background Worker или запуск на своём компьютере — порт не нужен
    app = web.Application()
    app.router.add_get("/", lambda r: web.Response(text="ok"))
    app.router.add_get("/health", lambda r: web.Response(text="ok"))
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(port)).start()
    logging.info("health server on port %s", port)
    return runner


async def main():
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    await bot.delete_webhook(drop_pending_updates=False)  # вебхук мешает polling
    health = await start_health_server()
    await resume_orders(bot)
    try:
        await dp.start_polling(bot)
    finally:
        await provider.close()
        if health:
            await health.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
