import logging
import math
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database import database
from database.promocodes import CODE_RE, MSK_TZ, PromoModel
from misc import (
    answer_menu_photo,
    errors_logging,
    format_msk_dt,
    format_promo_effect,
    format_promo_short,
)

logger = logging.getLogger(__name__)
router = Router()

PAGE_SIZE = 6
GEN_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

TYPE_LABELS = {
    "discount_percent": "Скидка (%)",
    "gift_days": "Подарочные дни",
    "bonus_days": "Бонусные дни к оплате",
}


class PromoCreateStates(StatesGroup):
    choosing_type = State()
    waiting_for_code = State()
    waiting_for_value = State()
    waiting_for_max_uses = State()
    waiting_for_expires = State()
    confirming = State()


def _promo_status_info(promo: PromoModel) -> str:
    now = datetime.now(timezone.utc)
    if not promo.is_active:
        return "5258362429389152256"
    if promo.is_expired(now):
        return "5260412365739925015"
    if promo.is_exhausted():
        return "5260412365739925015"
    return "5258165702707125574"


def _format_limit(used: int, max_uses: int | None) -> str:
    return f"{used} / {'∞' if max_uses is None else max_uses}"


def _parse_msk_expiry(text: str) -> tuple[str | None, str | None]:
    raw = text.strip()
    dt_msk: datetime | None = None

    for fmt, end_of_day in (("%d.%m.%Y %H:%M", False), ("%d.%m.%Y", True)):
        try:
            parsed = datetime.strptime(raw, fmt)
            if end_of_day:
                parsed = parsed.replace(hour=23, minute=59, second=59)
            dt_msk = parsed.replace(tzinfo=MSK_TZ)
            break
        except ValueError:
            continue

    if dt_msk is None:
        return None, "Неверный формат даты. Введите ДД.ММ.ГГГГ или ДД.ММ.ГГГГ ЧЧ:ММ по МСК (UTC+3)."

    dt_utc = dt_msk.astimezone(timezone.utc)
    if dt_utc <= datetime.now(timezone.utc):
        return None, "Дата окончания должна быть в будущем (по МСК)."

    return dt_utc.isoformat(), None


async def _generate_unique_code() -> str:
    for _ in range(20):
        code = "".join(secrets.choice(GEN_ALPHABET) for _ in range(8))
        if not await database.promocodes.get_by_code(code):
            return code
    return "".join(secrets.choice(GEN_ALPHABET) for _ in range(12))


async def _build_promo_card(promo_id: int, bot_username: str):
    stats = await database.promocodes.get_stats(promo_id, recent_limit=5)
    if not stats:
        return None, None

    promo = stats.promo
    icon = _promo_status_info(promo)
    effect = format_promo_effect(promo.promo_type, promo.value)
    deep_link = f"https://t.me/{bot_username}?start=promo_{promo.code}"

    caption = (
        f"<tg-emoji emoji-id='{icon}'>ℹ️</tg-emoji> Промокод: <b>{promo.code}</b>\n"
        f"<blockquote>"
        f"<tg-emoji emoji-id='5258185631355378853'>✨</tg-emoji> Промокод даёт {effect}\n"
        f"<tg-emoji emoji-id='5260341314095947411'>✅</tg-emoji> Использований: <b>{_format_limit(promo.used_count, promo.max_uses)}</b>\n\n"
        f"<tg-emoji emoji-id='5258071638628377037'>❌</tg-emoji> Срок действия: <b>{format_msk_dt(promo.expires_at)}</b>\n"
        f"<tg-emoji emoji-id='5260416304224936047'>ℹ️</tg-emoji> Создан: <i>{format_msk_dt(promo.created_at)}</i>"
        f"</blockquote>\n\n"
        f"<tg-emoji emoji-id='5260730055880876557'>⛓️</tg-emoji> Ссылка для активации:\n<code>{deep_link}</code>"
    )

    builder = InlineKeyboardBuilder()
    if promo.is_active:
        builder.button(
            text="Отключить",
            callback_data=f"admin_promo_toggle_{promo.id}",
            style="primary",
            icon_custom_emoji_id="5260249440450520061",
        )
    else:
        builder.button(
            text="Включить",
            callback_data=f"admin_promo_toggle_{promo.id}",
            style="success",
            icon_custom_emoji_id="5260416304224936047",
        )
    builder.button(
        text="Удалить",
        callback_data=f"admin_promo_delete_{promo.id}",
        style="danger",
        icon_custom_emoji_id="5258389041006518073",
    )
    builder.button(
        text="К списку",
        callback_data="admin_promo_list_0",
        icon_custom_emoji_id="5258236805890710909",
    )
    return caption, builder.adjust(1).as_markup()


async def _show_value_prompt(target: CallbackQuery | Message, promo_type: str):
    if promo_type == "discount_percent":
        text = (
            "Введите размер скидки в процентах (целое число от <b>1</b> до <b>99</b>).\n\n"
            "<i>Минимальная итоговая цена оплаты (ограничение YooKassa) — 10₽.</i>"
        )
    elif promo_type == "gift_days":
        text = (
            "Введите количество подарочных дней (целое число от <b>1</b> до <b>3650</b>).\n\n"
            "<i>Дни начисляются ко всем существующим подпискам пользователя.</i>"
        )
    else:
        text = (
            "Введите количество бонусных дней при оплате (целое число от <b>1</b> до <b>3650</b>)."
        )

    builder = InlineKeyboardBuilder()
    builder.button(
        text="Отмена",
        callback_data="admin_promocodes",
        icon_custom_emoji_id="5258236805890710909",
    )
    kb = builder.adjust(1).as_markup()
    if isinstance(target, CallbackQuery):
        await target.message.edit_caption(caption=text, parse_mode="HTML", reply_markup=kb)
    else:
        await answer_menu_photo(target, caption=text, parse_mode="HTML", reply_markup=kb)


async def _show_confirm_prompt(target: CallbackQuery | Message, state: FSMContext):
    data = await state.get_data()
    promo_type = data["promo_type"]
    code = data["code"]
    value = data["value"]
    max_uses = data.get("max_uses")
    expires_at = data.get("expires_at")

    extra = ""
    if promo_type == "discount_percent":
        extra = "\n\n<i>Минимальная цена оплаты — 10₽</i>"
    elif promo_type == "gift_days":
        extra = "\n\n<i>Начисляется ко всем подпискам пользователя; если подписок нет — не применяется</i>"

    caption = (
        f"Промокод: <b>{code}</b>\n"
        f"<blockquote>"
        f"<tg-emoji emoji-id='5258185631355378853'>✨</tg-emoji> Промокод даёт {format_promo_effect(promo_type, value)}\n"
        f"<tg-emoji emoji-id='5260341314095947411'>✅</tg-emoji> Лимит активаций: <b>{'Безлимит' if max_uses is None else max_uses}</b>\n"
        f"<tg-emoji emoji-id='5258071638628377037'>❌</tg-emoji> Срок действия: <b>{format_msk_dt(expires_at)}</b>"
        f"{extra}</blockquote>\n\n"
        "<i>Проверьте данные и нажмите «Создать».</i>"
    )
    builder = InlineKeyboardBuilder()
    builder.button(
        text="Создать",
        callback_data="admin_promo_confirm",
        style="success",
        icon_custom_emoji_id="5260416304224936047",
    )
    builder.button(
        text="Отмена",
        callback_data="admin_promocodes",
        style="danger",
        icon_custom_emoji_id="5258389041006518073",
    )
    await state.set_state(PromoCreateStates.confirming)
    kb = builder.adjust(1).as_markup()
    if isinstance(target, CallbackQuery):
        await target.message.edit_caption(caption=caption, parse_mode="HTML", reply_markup=kb)
    else:
        await answer_menu_photo(target, caption=caption, parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data == "admin_promocodes")
@errors_logging
async def admin_promocodes_menu(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    summary = await database.promocodes.get_summary()

    builder = InlineKeyboardBuilder()
    builder.button(
        text="Создать промокод",
        callback_data="admin_promo_create",
        style="success",
        icon_custom_emoji_id="5258362837411045098",
    )
    builder.button(
        text="Список промокодов",
        callback_data="admin_promo_list_0",
        style="primary",
        icon_custom_emoji_id="5258513401784573443",
    )
    builder.button(
        text="Назад",
        callback_data="admin_menu",
        icon_custom_emoji_id="5258236805890710909",
    )

    caption = (
        f"<tg-emoji emoji-id='5257965174979042426'>📋</tg-emoji> Всего промокодов: <b>{summary['total']}</b>\n"
        f"<tg-emoji emoji-id='5260416304224936047'>✨</tg-emoji> Активных сейчас: <b>{summary['active']}</b>\n"
        f"<tg-emoji emoji-id='5260341314095947411'>🔗</tg-emoji> Всего использований: <b>{summary['total_usages']}</b>\n\n"
        "<i>Выберите действие кнопками ниже</i>"
    )
    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption=caption,
        parse_mode="HTML",
        reply_markup=builder.adjust(1).as_markup(),
    )


# --- Мастер создания ---

@router.callback_query(F.data == "admin_promo_create")
@errors_logging
async def admin_promo_create(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(PromoCreateStates.choosing_type)

    builder = InlineKeyboardBuilder()
    builder.button(
        text="Скидка (%)",
        callback_data="admin_promo_type:discount_percent",
        style="primary",
        icon_custom_emoji_id="5258204546391351475",
    )
    builder.button(
        text="Бонусные дни к оплате",
        callback_data="admin_promo_type:bonus_days",
        style="primary",
        icon_custom_emoji_id="5323404142809467476",
    )
    builder.button(
        text="Подарочные дни",
        callback_data="admin_promo_type:gift_days",
        style="success",
        icon_custom_emoji_id="5323761960829862762",
    )
    builder.button(
        text="Отмена",
        callback_data="admin_promocodes",
        icon_custom_emoji_id="5258236805890710909",
    )

    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption=(
            "Выберите тип промокода:\n\n"
            "<tg-emoji emoji-id='5258204546391351475'>💳</tg-emoji> <b>Скидка (%)</b> — уменьшает стоимость оплаты (не ниже 10₽)\n"
            "<tg-emoji emoji-id='5323404142809467476'>➕</tg-emoji> <b>Бонусные дни к оплате</b> — добавляет дни при покупке/продлении\n"
            "<tg-emoji emoji-id='5323761960829862762'>⚡️</tg-emoji> <b>Подарочные дни</b> — добавляет дни сразу без оплаты ко всем подпискам"
        ),
        parse_mode="HTML",
        reply_markup=builder.adjust(1).as_markup(),
    )


@router.callback_query(PromoCreateStates.choosing_type, F.data.startswith("admin_promo_type:"))
@errors_logging
async def admin_promo_type_chosen(callback: CallbackQuery, state: FSMContext):
    promo_type = callback.data.removeprefix("admin_promo_type:")
    if promo_type not in TYPE_LABELS:
        await callback.answer("Некорректный тип", show_alert=True)
        return

    await state.update_data(promo_type=promo_type)
    await state.set_state(PromoCreateStates.waiting_for_code)

    builder = InlineKeyboardBuilder()
    builder.button(
        text="Сгенерировать код",
        callback_data="admin_promo_gen_code",
        style="primary",
        icon_custom_emoji_id="5323761960829862762",
    )
    builder.button(
        text="Отмена",
        callback_data="admin_promocodes",
        icon_custom_emoji_id="5258236805890710909",
    )

    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption=(
            f"Выбран тип: <b>{TYPE_LABELS[promo_type]}</b>\n\n"
            "<tg-emoji emoji-id='5370546867786523009'>📝</tg-emoji> Отправьте код промокода (2–32 символа: латиница, цифры, <code>_</code> или <code>-</code>) "
            "или нажмите «Сгенерировать код»."
        ),
        parse_mode="HTML",
        reply_markup=builder.adjust(1).as_markup(),
    )


@router.callback_query(PromoCreateStates.waiting_for_code, F.data == "admin_promo_gen_code")
@errors_logging
async def admin_promo_gen_code(callback: CallbackQuery, state: FSMContext):
    code = await _generate_unique_code()
    await state.update_data(code=code)
    data = await state.get_data()
    await state.set_state(PromoCreateStates.waiting_for_value)
    await callback.answer(f"Сгенерирован код: {code}", cache_time=1)
    await _show_value_prompt(callback, data["promo_type"])


@router.message(PromoCreateStates.waiting_for_code)
@errors_logging
async def admin_promo_code_input(message: Message, state: FSMContext):
    builder = InlineKeyboardBuilder()
    builder.button(
        text="Отмена",
        callback_data="admin_promocodes",
        icon_custom_emoji_id="5258236805890710909",
    )

    if not message.text:
        await answer_menu_photo(
            message,
            caption="Пожалуйста, отправьте код текстовым сообщением.",
            parse_mode="HTML",
            reply_markup=builder.adjust(1).as_markup(),
        )
        return

    code = message.text.strip().upper()
    if not CODE_RE.match(code):
        await answer_menu_photo(
            message,
            caption=(
                "Некорректный код\n\n"
                "<tg-emoji emoji-id='5258474669769497337'>❗️</tg-emoji> Допустимо 2–32 символа: латинские буквы, цифры, <code>_</code> или <code>-</code>.\n\n"
                "<i>Введите код ещё раз:</i>"
            ),
            parse_mode="HTML",
            reply_markup=builder.adjust(1).as_markup(),
        )
        return

    if await database.promocodes.get_by_code(code):
        await answer_menu_photo(
            message,
            caption=f"Промокод <b>{code}</b> уже существует. Введите другой код:",
            parse_mode="HTML",
            reply_markup=builder.adjust(1).as_markup(),
        )
        return

    await state.update_data(code=code)
    data = await state.get_data()
    await state.set_state(PromoCreateStates.waiting_for_value)
    await _show_value_prompt(message, data["promo_type"])


@router.message(PromoCreateStates.waiting_for_value)
@errors_logging
async def admin_promo_value_input(message: Message, state: FSMContext):
    data = await state.get_data()
    promo_type = data["promo_type"]

    cancel_kb = InlineKeyboardBuilder()
    cancel_kb.button(
        text="Отмена",
        callback_data="admin_promocodes",
        icon_custom_emoji_id="5258236805890710909",
    )

    if not message.text or not message.text.strip().isdigit():
        await answer_menu_photo(
            message,
            caption="<i>Введите целое положительное число:</i>",
            parse_mode="HTML",
            reply_markup=cancel_kb.adjust(1).as_markup(),
        )
        return

    value = int(message.text.strip())
    if promo_type == "discount_percent" and not (1 <= value <= 99):
        await answer_menu_photo(
            message,
            caption="Размер скидки должен быть от <b>1</b> до <b>99</b> процентов:",
            parse_mode="HTML",
            reply_markup=cancel_kb.adjust(1).as_markup(),
        )
        return
    if promo_type != "discount_percent" and not (1 <= value <= 3650):
        await answer_menu_photo(
            message,
            caption="Количество дней должно быть от <b>1</b> до <b>3650</b>:",
            parse_mode="HTML",
            reply_markup=cancel_kb.adjust(1).as_markup(),
        )
        return

    await state.update_data(value=value)
    await state.set_state(PromoCreateStates.waiting_for_max_uses)

    builder = InlineKeyboardBuilder()
    builder.button(
        text="Безлимит",
        callback_data="admin_promo_unlimited",
        style="primary",
        icon_custom_emoji_id="5271934788037517525",
    )
    builder.button(
        text="Отмена",
        callback_data="admin_promocodes",
        icon_custom_emoji_id="5258236805890710909",
    )
    await answer_menu_photo(
        message,
        caption=(
            "Введите максимальное количество активаций (целое число ≥ 1) "
            'или нажмите "Безлимит".\n\n'
            "<i>Для скидочных и бонусных промокодов активация списывается только после оплаты</i>"
        ),
        parse_mode="HTML",
        reply_markup=builder.adjust(1).as_markup(),
    )


async def _show_expires_prompt(target: CallbackQuery | Message):
    builder = InlineKeyboardBuilder()
    builder.button(text="Бессрочный", callback_data="admin_promo_exp:never", style="primary")
    builder.button(text="24 часа", callback_data="admin_promo_exp:24h", style="primary")
    builder.button(text="7 дней", callback_data="admin_promo_exp:7d", style="primary")
    builder.button(text="30 дней", callback_data="admin_promo_exp:30d", style="primary")
    builder.button(
        text="Отмена",
        callback_data="admin_promocodes",
        icon_custom_emoji_id="5258236805890710909",
    )
    caption = (
        "Укажите срок действия <b>по МСК (UTC+3)</b>:\n"
        "выберите вариант кнопкой ниже или введите дату вручную в формате "
        "<code>ДД.ММ.ГГГГ</code> либо <code>ДД.ММ.ГГГГ ЧЧ:ММ</code>\n"
        "<i>(если время не указано — до 23:59 МСК)</i>."
    )
    kb = builder.adjust(1, 3, 1).as_markup()
    if isinstance(target, CallbackQuery):
        await target.message.edit_caption(caption=caption, parse_mode="HTML", reply_markup=kb)
    else:
        await answer_menu_photo(target, caption=caption, parse_mode="HTML", reply_markup=kb)


@router.callback_query(PromoCreateStates.waiting_for_max_uses, F.data == "admin_promo_unlimited")
@errors_logging
async def admin_promo_unlimited(callback: CallbackQuery, state: FSMContext):
    await state.update_data(max_uses=None)
    await state.set_state(PromoCreateStates.waiting_for_expires)
    await callback.answer(cache_time=1)
    await _show_expires_prompt(callback)


@router.message(PromoCreateStates.waiting_for_max_uses)
@errors_logging
async def admin_promo_max_uses_input(message: Message, state: FSMContext):
    builder = InlineKeyboardBuilder()
    builder.button(text="Безлимит", callback_data="admin_promo_unlimited", style="primary")
    builder.button(
        text="Отмена",
        callback_data="admin_promocodes",
        icon_custom_emoji_id="5258236805890710909",
    )

    if not message.text or not message.text.strip().isdigit() or int(message.text.strip()) < 1:
        await answer_menu_photo(
            message,
            caption="Введите целое число ≥ 1 или нажмите «Безлимит».",
            parse_mode="HTML",
            reply_markup=builder.adjust(1).as_markup(),
        )
        return

    await state.update_data(max_uses=int(message.text.strip()))
    await state.set_state(PromoCreateStates.waiting_for_expires)
    await _show_expires_prompt(message)


@router.callback_query(PromoCreateStates.waiting_for_expires, F.data.startswith("admin_promo_exp:"))
@errors_logging
async def admin_promo_exp_preset(callback: CallbackQuery, state: FSMContext):
    preset = callback.data.removeprefix("admin_promo_exp:")
    now = datetime.now(timezone.utc)
    if preset == "never":
        expires_at = None
    elif preset == "24h":
        expires_at = (now + timedelta(hours=24)).isoformat()
    elif preset == "7d":
        expires_at = (now + timedelta(days=7)).isoformat()
    elif preset == "30d":
        expires_at = (now + timedelta(days=30)).isoformat()
    else:
        await callback.answer("Некорректный вариант", show_alert=True)
        return

    await state.update_data(expires_at=expires_at)
    await callback.answer(cache_time=1)
    await _show_confirm_prompt(callback, state)


@router.message(PromoCreateStates.waiting_for_expires)
@errors_logging
async def admin_promo_exp_input(message: Message, state: FSMContext):
    if not message.text:
        await answer_menu_photo(
            message,
            caption="Отправьте дату в формате <code>ДД.ММ.ГГГГ</code> или <code>ДД.ММ.ГГГГ ЧЧ:ММ</code> по МСК (UTC+3).",
            parse_mode="HTML",
        )
        return

    expires_at, err = _parse_msk_expiry(message.text)
    if err:
        builder = InlineKeyboardBuilder()
        builder.button(text="Бессрочный", callback_data="admin_promo_exp:never", style="primary")
        builder.button(
            text="Отмена",
            callback_data="admin_promocodes",
            icon_custom_emoji_id="5258236805890710909",
        )
        await answer_menu_photo(
            message,
            caption=err,
            parse_mode="HTML",
            reply_markup=builder.adjust(1).as_markup(),
        )
        return

    await state.update_data(expires_at=expires_at)
    await _show_confirm_prompt(message, state)


@router.callback_query(PromoCreateStates.confirming, F.data == "admin_promo_confirm")
@errors_logging
async def admin_promo_confirm(callback: CallbackQuery, state: FSMContext, bot_info):
    data = await state.get_data()
    try:
        promo = await database.promocodes.create(
            code=data["code"],
            promo_type=data["promo_type"],
            value=data["value"],
            max_uses=data.get("max_uses"),
            expires_at=data.get("expires_at"),
        )
    except (ValueError, sqlite3.IntegrityError) as e:
        await state.clear()
        await callback.answer(f"Ошибка: {e}", show_alert=True)
        return

    await state.clear()
    await callback.answer(f"Промокод {promo.code} создан!", cache_time=1)
    caption, kb = await _build_promo_card(promo.id, bot_info.username)
    await callback.message.edit_caption(caption=caption, parse_mode="HTML", reply_markup=kb)


# --- Список и карточка ---

@router.callback_query(F.data.startswith("admin_promo_list_"))
@errors_logging
async def admin_promo_list(callback: CallbackQuery):
    raw_page = callback.data.removeprefix("admin_promo_list_")
    page = int(raw_page) if raw_page.isdigit() else 0

    promos, total = await database.promocodes.list_paginated(limit=PAGE_SIZE, offset=page * PAGE_SIZE)
    total_pages = max(1, math.ceil(total / PAGE_SIZE))
    if page >= total_pages:
        page = total_pages - 1
        promos, total = await database.promocodes.list_paginated(limit=PAGE_SIZE, offset=page * PAGE_SIZE)

    builder = InlineKeyboardBuilder()
    rows: list[int] = []

    if not promos:
        caption = "Промокодов пока нет."
    else:
        caption = f"<i>Страница {page + 1} из {total_pages}</i>"
        for p in promos:
            icon = _promo_status_info(p)
            short = format_promo_short(p.promo_type, p.value)
            limit = _format_limit(p.used_count, p.max_uses)
            builder.button(
                text=f"{p.code} | {short} | {limit}",
                callback_data=f"admin_promo_view_{p.id}",
                style="primary",
                icon_custom_emoji_id=icon
            )
            rows.append(1)

    builder.button(
        text="Создать промокод",
        callback_data="admin_promo_create",
        style="success",
        icon_custom_emoji_id="5258362837411045098",
    )
    rows.append(1)

    nav_count = 1
    if promos and total_pages > 1 and page > 0:
        builder.button(
            text="Пред. стр.",
            callback_data=f"admin_promo_list_{page - 1}",
            icon_custom_emoji_id='5258236805890710909',
        )
        nav_count += 1
    builder.button(
        text="В меню",
        callback_data="admin_promocodes",
        icon_custom_emoji_id="5257963315258204021",
    )
    if promos and total_pages > 1 and page + 1 < total_pages:
        builder.button(
            text="След. стр.",
            callback_data=f"admin_promo_list_{page + 1}",
            icon_custom_emoji_id='5260450573768990626',
        )
        nav_count += 1
    rows.append(nav_count)

    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption=caption,
        parse_mode="HTML",
        reply_markup=builder.adjust(*rows).as_markup(),
    )


@router.callback_query(F.data.startswith("admin_promo_view_"))
@errors_logging
async def admin_promo_view(callback: CallbackQuery, bot_info):
    promo_id = int(callback.data.removeprefix("admin_promo_view_"))
    caption, kb = await _build_promo_card(promo_id, bot_info.username)
    if caption is None:
        await callback.answer("Промокод не найден", show_alert=True)
        return

    await callback.answer(cache_time=1)
    await callback.message.edit_caption(caption=caption, parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data.startswith("admin_promo_toggle_"))
@errors_logging
async def admin_promo_toggle(callback: CallbackQuery, bot_info):
    promo_id = int(callback.data.removeprefix("admin_promo_toggle_"))
    promo = await database.promocodes.get_by_id(promo_id)
    if not promo:
        await callback.answer("Промокод не найден", show_alert=True)
        return

    new_state = not promo.is_active
    await database.promocodes.set_active(promo_id, new_state)
    await callback.answer("Включён" if new_state else "Отключён", cache_time=1)
    caption, kb = await _build_promo_card(promo_id, bot_info.username)
    await callback.message.edit_caption(caption=caption, parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data.startswith("admin_promo_delete_"))
@errors_logging
async def admin_promo_delete(callback: CallbackQuery):
    promo_id = int(callback.data.removeprefix("admin_promo_delete_"))
    promo = await database.promocodes.get_by_id(promo_id)
    if not promo:
        await callback.answer("Промокод не найден", show_alert=True)
        return

    builder = InlineKeyboardBuilder()
    builder.button(
        text="Удалить",
        callback_data=f"admin_promo_purge_{promo_id}",
        style="danger",
        icon_custom_emoji_id="5258389041006518073",
    )
    builder.button(
        text="Отмена",
        callback_data=f"admin_promo_view_{promo_id}",
        icon_custom_emoji_id="5258236805890710909",
    )
    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption=(
            f"Вы уверены, что хотите удалить промокод <b>{promo.code}</b> вместе с историей активаций? "
            "Действие необратимо."
        ),
        parse_mode="HTML",
        reply_markup=builder.adjust(1).as_markup(),
    )


@router.callback_query(F.data.startswith("admin_promo_purge_"))
@errors_logging
async def admin_promo_purge(callback: CallbackQuery):
    promo_id = int(callback.data.removeprefix("admin_promo_purge_"))
    promo = await database.promocodes.get_by_id(promo_id)
    code = promo.code if promo else str(promo_id)
    await database.promocodes.delete(promo_id)
    logger.info(f"Админ {callback.from_user.id} удалил промокод {code}")

    await callback.answer(f"Промокод {code} удалён", cache_time=1)
    # Возвращаем на список промокодов
    summary = await database.promocodes.get_summary()
    builder = InlineKeyboardBuilder()
    builder.button(
        text="Создать промокод",
        callback_data="admin_promo_create",
        style="success",
        icon_custom_emoji_id="5258362837411045098",
    )
    builder.button(
        text="Список промокодов",
        callback_data="admin_promo_list_0",
        style="primary",
        icon_custom_emoji_id="5258513401784573443",
    )
    builder.button(
        text="Назад",
        callback_data="admin_menu",
        icon_custom_emoji_id="5258236805890710909",
    )
    await callback.message.edit_caption(
        caption=(
            f'<tg-emoji emoji-id="5260416304224936047">✅</tg-emoji> Промокод <b>{code}</b> удалён.\n\n'
            f"Всего промокодов: <b>{summary['total']}</b>\n"
            f"Активных сейчас: <b>{summary['active']}</b>\n"
            f"Всего использований: <b>{summary['total_usages']}</b>"
        ),
        parse_mode="HTML",
        reply_markup=builder.adjust(1).as_markup(),
    )
