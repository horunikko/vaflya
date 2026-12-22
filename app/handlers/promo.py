import logging
from aiogram import F, Router, Bot
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext

from config import config
from database import database
from database.promocodes import PromoModel
from service.remna import remna
from misc import answer_menu_photo, day_word, errors_logging, format_promo_effect

logger = logging.getLogger(__name__)
router = Router()
_gift_in_progress: set[int] = set()


class PromoStates(StatesGroup):
    waiting_for_code = State()


async def get_valid_active_promo(user_id: int) -> PromoModel | None:
    """Возвращает прикреплённый к пользователю промокод, если он ещё валиден.
    Если истёк / отключён / исчерпан / уже использован — автоматически открепляет."""
    attached = await database.promocodes.get_user_active_promo(user_id)
    if not attached:
        return None
    promo, err = await database.promocodes.validate_for_user(attached.code, user_id)
    if err or not promo:
        await database.promocodes.detach_from_user(user_id)
        return None
    return promo


async def apply_promocode_code(
    message: Message,
    bot: Bot,
    user_id: int,
    username: str,
    raw_code: str,
    state: FSMContext | None = None,
) -> bool:
    """Общая логика применения промокода для ручного ввода и диплинка /start promo_CODE."""
    code = (raw_code or "").strip()
    if not code:
        builder = InlineKeyboardBuilder()
        builder.button(
            text='Назад',
            callback_data='bonus_system',
            icon_custom_emoji_id='5258236805890710909'
        )
        await answer_menu_photo(
            message,
            caption='<tg-emoji emoji-id="5275969776668134187">❗️</tg-emoji> Промокод не указан.',
            parse_mode='HTML',
            reply_markup=builder.adjust(1).as_markup()
        )
        return False

    promo, err = await database.promocodes.validate_for_user(code, user_id)
    if err or not promo:
        builder = InlineKeyboardBuilder()
        builder.button(
            text='Назад',
            callback_data='bonus_system',
            icon_custom_emoji_id='5258236805890710909'
        )
        hint = "\n\nПопробуйте ввести другой код или нажмите «Назад»." if state is not None else ""
        await answer_menu_photo(
            message,
            caption=f'<tg-emoji emoji-id="5260412365739925015">🚫</tg-emoji> {err}{hint}',
            parse_mode='HTML',
            reply_markup=builder.adjust(1).as_markup()
        )
        return False

    if promo.promo_type in ("discount_percent", "bonus_days"):
        await database.promocodes.attach_to_user(user_id, promo.id)
        if state is not None:
            await state.clear()

        effect = format_promo_effect(promo.promo_type, promo.value)
        note = ""
        if promo.promo_type == "discount_percent":
            note = "\n\n<i>Минимальная итоговая сумма оплаты — 10₽.</i>"

        builder = InlineKeyboardBuilder()
        builder.button(
            text='Подписки',
            callback_data='subs',
            style='success',
            icon_custom_emoji_id='5226513232549664618'
        )
        builder.button(
            text='Бонусная система',
            callback_data='bonus_system',
            style='primary',
            icon_custom_emoji_id='5258165702707125574'
        )
        builder.button(
            text='В меню',
            callback_data='menu',
            icon_custom_emoji_id='5257963315258204021'
        )

        await answer_menu_photo(
            message,
            caption=(
                f'<tg-emoji emoji-id="5260726538302660868">✅</tg-emoji> Промокод <b>{promo.code}</b> прикреплён!\n\n'
                f'<tg-emoji emoji-id="5323761960829862762">✨</tg-emoji> Бонус: <b>{effect}</b>\n'
                f'Он применится при следующей оплате подписки (списание активации происходит только после оплаты).{note}'
            ),
            parse_mode='HTML',
            reply_markup=builder.adjust(1).as_markup()
        )
        logger.info(f"Пользователь {username} ({user_id}) прикрепил промокод {promo.code}")
        return True

    # gift_days: начисляем ко всем существующим подпискам пользователя
    if user_id in _gift_in_progress:
        await message.answer("Промокод уже активируется, подождите секунду...")
        return False

    _gift_in_progress.add(user_id)
    try:
        usernames = await remna.user_name(tg_id=str(user_id))
        if not usernames:
            if state is not None:
                await state.clear()
            builder = InlineKeyboardBuilder()
            builder.button(
                text='Подписки',
                callback_data='subs',
                style='success',
                icon_custom_emoji_id='5226513232549664618'
            )
            builder.button(
                text='В меню',
                callback_data='menu',
                icon_custom_emoji_id='5257963315258204021'
            )
            await answer_menu_photo(
                message,
                caption=(
                    f'<tg-emoji emoji-id="5258474669769497337">❗️</tg-emoji> У вас пока нет ни одной подписки, '
                    f'поэтому промокод <b>{promo.code}</b> не был применён.\n\n'
                    'Сначала оформите подписку или активируйте пробный период, а затем введите промокод снова.'
                ),
                parse_mode='HTML',
                reply_markup=builder.adjust(1).as_markup()
            )
            return False

        ok, reserve_err = await database.promocodes.reserve_gift_usage(promo.id, user_id)
        if not ok:
            if state is not None:
                await state.clear()
            builder = InlineKeyboardBuilder()
            builder.button(
                text='Назад',
                callback_data='bonus_system',
                icon_custom_emoji_id='5258236805890710909'
            )
            await answer_menu_photo(
                message,
                caption=f'<tg-emoji emoji-id="5260412365739925015">🚫</tg-emoji> {reserve_err}',
                parse_mode='HTML',
                reply_markup=builder.adjust(1).as_markup()
            )
            return False

        updated: list[str] = []
        try:
            for sub_name in usernames:
                await remna.update_user(username=sub_name, days=promo.value)
                await database.notifications.create_or_update(username=sub_name, notify_days=None)
                updated.append(sub_name)
        except Exception:
            if not updated:
                await database.promocodes.rollback_gift_usage(promo.id, user_id)
            raise

        if state is not None:
            await state.clear()

        if len(updated) == 1:
            detail = f'К вашей подписке <b>{updated[0]}</b> добавлено <b>+{promo.value} {day_word(promo.value)}</b>!'
        else:
            detail = f'Ко всем вашим подпискам ({len(updated)} шт.) добавлено <b>+{promo.value} {day_word(promo.value)}</b>!'

        builder = InlineKeyboardBuilder()
        builder.button(
            text='Мои подписки',
            callback_data='get_subs',
            style='success',
            icon_custom_emoji_id='5258513401784573443'
        )
        builder.button(
            text='В меню',
            callback_data='menu',
            icon_custom_emoji_id='5257963315258204021'
        )

        await answer_menu_photo(
            message,
            caption=f'<tg-emoji emoji-id="5260416304224936047">✅</tg-emoji> Промокод <b>{promo.code}</b> активирован!\n\n{detail}',
            parse_mode='HTML',
            reply_markup=builder.adjust(1).as_markup()
        )

        a_link = f'<a href="tg://user?id={user_id}">' if username.isdigit() else f'<a href="tg://resolve?domain={username}">'
        if config.telegram.log_chat_id:
            await bot.send_message(
                chat_id=config.telegram.log_chat_id,
                message_thread_id=config.telegram.log_trial_topic_id,
                text=(
                    f'<tg-emoji emoji-id="5323761960829862762">🎁</tg-emoji> Пользователь {a_link}<b>{username}</b></a> '
                    f'активировал промокод <b>{promo.code}</b> (+{promo.value} {day_word(promo.value)} '
                    f'к {len(updated)} подп.)!'
                ),
                parse_mode='HTML'
            )

        logger.info(
            f"Пользователь {username} ({user_id}) активировал подарочный промокод {promo.code} "
            f"(+{promo.value} дн. к {len(updated)} подпискам)"
        )
        return True
    finally:
        _gift_in_progress.discard(user_id)


@router.callback_query(F.data == "promo_enter")
@errors_logging
async def promo_enter(callback: CallbackQuery, state: FSMContext):
    await state.set_state(PromoStates.waiting_for_code)
    builder = InlineKeyboardBuilder()
    builder.button(
        text='Назад',
        callback_data='bonus_system',
        icon_custom_emoji_id='5258236805890710909'
    )
    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption='Отправьте промокод текстовым сообщением:',
        parse_mode='HTML',
        reply_markup=builder.adjust(1).as_markup()
    )


@router.message(PromoStates.waiting_for_code)
@errors_logging
async def promo_code_received(message: Message, state: FSMContext, bot: Bot):
    if not message.text:
        await message.answer("Пожалуйста, отправьте промокод текстовым сообщением.")
        return

    username = message.from_user.username if message.from_user.username else str(message.from_user.id)
    await apply_promocode_code(
        message=message,
        bot=bot,
        user_id=message.from_user.id,
        username=username,
        raw_code=message.text,
        state=state,
    )


@router.callback_query(F.data == "promo_detach")
@errors_logging
async def promo_detach(callback: CallbackQuery, state: FSMContext):
    await database.promocodes.detach_from_user(callback.from_user.id)
    await callback.answer("Промокод откреплён", cache_time=1)
    from .referral import render_bonus_menu
    await render_bonus_menu(callback, state)
