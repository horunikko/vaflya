import logging
from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.types import CallbackQuery

from config import config
from misc import day_word, errors_logging, format_promo_effect
from database import database
from handlers.promo import get_valid_active_promo


logger = logging.getLogger(__name__)
router = Router()


async def render_bonus_menu(callback: CallbackQuery, state: FSMContext | None = None):
    if state is not None:
        await state.clear()

    user_id = callback.from_user.id
    active_promo = await get_valid_active_promo(user_id)

    builder = InlineKeyboardBuilder()
    builder.button(
        text='Ввести промокод',
        callback_data='promo_enter',
        icon_custom_emoji_id='5258204546391351475',
        style='success'
    )
    if active_promo:
        builder.button(
            text='Открепить промокод',
            callback_data='promo_detach',
            icon_custom_emoji_id='5258389041006518073',
            style='danger'
        )
    if config.subscription.ref_bonus_days:
        if await database.users.has_payed_sub(user_id):
            builder.button(
                text='Реферальная ссылка',
                callback_data='ref_stats',
                icon_custom_emoji_id='5260730055880876557',
                style='primary'
            )
        builder.button(
            text='Информация',
            callback_data='ref_manual',
            icon_custom_emoji_id='5258474669769497337',
            style='primary'
        )
    builder.button(
        text='В меню',
        callback_data='menu',
        icon_custom_emoji_id='5257963315258204021'
    )

    promo_line = ""
    if active_promo:
        effect = format_promo_effect(active_promo.promo_type, active_promo.value)
        promo_line = (
            f'<tg-emoji emoji-id="5323761960829862762">✨</tg-emoji> Активный промокод: '
            f'<b>{active_promo.code}</b> на {effect}\n\n'
        )

    await callback.message.edit_caption(
        caption=f'{promo_line}<i>Выберите действие кнопками ниже</i>',
        parse_mode='HTML',
        reply_markup=builder.adjust(1).as_markup()
    )


# Основное меню бонусной системы (поддерживает старый callback_data='ref_system')
@router.callback_query(F.data.in_({'ref_system', 'bonus_system'}))
@errors_logging
async def ref_system_menu(callback: CallbackQuery, state: FSMContext):
    await callback.answer(cache_time=1)
    await render_bonus_menu(callback, state)


# мануал по реферальной системе
@router.callback_query(F.data == 'ref_manual')
@errors_logging
async def ref_manual(callback: CallbackQuery):
    await callback.answer(cache_time=1)
    ref_bonus_days = config.subscription.ref_bonus_days

    builder = InlineKeyboardBuilder()
    if await database.users.has_payed_sub(callback.from_user.id):
        builder.button(
            text='Реферальная ссылка',
            callback_data='ref_stats',
            icon_custom_emoji_id='5260730055880876557',
            style='success'
        )
    builder.button(
        text='Назад',
        callback_data='bonus_system',
        icon_custom_emoji_id='5258236805890710909'
    )

    await callback.message.edit_caption(
        caption='<tg-emoji emoji-id="5323761960829862762">✨</tg-emoji> За <b>первую</b> покупку каждого приглашённого вами пользователя <b>вы</b> и <b>новый пользователь</b> '
        f'получите по <b>{ref_bonus_days} {day_word(days=ref_bonus_days, iskl=True)}</b> к вашим подпискам\n\n'
        '<tg-emoji emoji-id="5258474669769497337">❗️</tg-emoji> Для получения бонуса за приглашённых людей, вам необходимо иметь платную подписку!\n\n'
        '<tg-emoji emoji-id="5258073068852485953">🔗</tg-emoji> Свою ссылку вы можете найти по кнопке ниже. '
        'В том же разделе есть статистика по приглашённым пользователям и бонусным дням',
        parse_mode='HTML',
        reply_markup=builder.adjust(1).as_markup()
    )


@router.callback_query(F.data == 'ref_stats')
@errors_logging
async def ref_stats(callback: CallbackQuery, bot_info):
    await callback.answer(cache_time=1)
    ref_bonus_days = config.subscription.ref_bonus_days
    user = await database.users.get_user(callback.from_user.id)
    if user is None:
        await database.users.create(
            tg_id=callback.from_user.id,
            username=callback.from_user.username.lower() if callback.from_user.username else None
        )
        user = await database.users.get_user(callback.from_user.id)

    ref_url = f'https://t.me/{bot_info.username}?start={user.referral_code}'
    bonus_days = ref_bonus_days * user.referral_count

    builder = InlineKeyboardBuilder()
    builder.button(
        text='Назад',
        callback_data='bonus_system',
        icon_custom_emoji_id='5258236805890710909'
    )

    await callback.message.edit_caption(
        caption=f'<tg-emoji emoji-id="5260730055880876557">📎</tg-emoji> <b>Ваша ссылка:</b>\n<code>{ref_url}</code> <i>(нажмите, чтобы скопировать)</i>\n\n'
        f'<tg-emoji emoji-id="5258513401784573443">👤</tg-emoji> Количество приведённых вами пользователей: {user.referral_count}\n'
        f'<tg-emoji emoji-id="5258108352008823107">✨</tg-emoji> Суммарное количество бонусных дней: {bonus_days}\n\n'
        f'<i>За каждого приведённого человека вы получите по <b>{ref_bonus_days} {day_word(ref_bonus_days)}</b> ко всем вашим подпискам!</i>',
        parse_mode='HTML',
        reply_markup=builder.adjust(1).as_markup()
    )
