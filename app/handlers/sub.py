import logging
from aiogram import F, Router, Bot
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from misc import (
    choose_action, day_word, sub_action, suffix, price_list,
    errors_logging, UserStats, calc_discounted_price, format_promo_effect
)

from service.remna import remna
from payment.yookassa import create_payment
from handlers.promo import get_valid_active_promo
from database.promocodes import PromoModel

from database import database
from config import config


logger = logging.getLogger(__name__)
router = Router()
_trial_in_progress: set[int] = set()


# главное меню подписок по кнопке Подписки
@router.callback_query(F.data == 'subs')
@errors_logging
async def subs_menu(callback: CallbackQuery):
    await callback.answer(cache_time=1)
    tg_id = str(callback.from_user.id)
    res = await remna.user_name(tg_id=tg_id)

    builder = InlineKeyboardBuilder()
    builder.button(
        text='Новая подписка', 
        callback_data=f"{'is_buy' if res else 'month_'}",
        style='success', 
        icon_custom_emoji_id='5258362837411045098'
    )
    if res:
        builder.button(
            text='Мои подписки', 
            callback_data='get_subs', 
            style='primary',
            icon_custom_emoji_id='5258513401784573443'
        )
    elif config.subscription.trial_days:
        builder.button(
            text='Пробный период', 
            callback_data='AYS',
            style='primary', 
            icon_custom_emoji_id='5199457120428249992'
        )

    if config.telegram.proxy:
        builder.button(
            text='ТГ Прокси', 
            callback_data='proxy', 
            style='primary', 
            icon_custom_emoji_id='5258073068852485953'
        )

    builder.button(
        text='В меню', 
        callback_data='menu', 
        icon_custom_emoji_id='5257963315258204021'
    )
    await callback.message.edit_caption(
        caption='<i>Выберите действие кнопками ниже</i>',
        parse_mode='HTML',
        reply_markup=builder.adjust(1).as_markup()
    )


# кнопка Прокси (работает только если указан tg_proxy)
@router.callback_query(F.data == 'proxy')
@errors_logging
async def proxy(callback: CallbackQuery):
    await callback.answer(cache_time=1)
    builder = InlineKeyboardBuilder()

    builder.button(
        text='Подключить',
        url=config.telegram.proxy, 
        icon_custom_emoji_id='5323404142809467476', 
        style='success'
    )
    builder.button(
        text='Назад', 
        callback_data='subs', 
        icon_custom_emoji_id='5258236805890710909'
    )
    await callback.message.edit_caption(
        caption=f'Наш прокси:\n\n{config.telegram.proxy}\n\n'
        '<blockquote><tg-emoji emoji-id="5357069174512303778">✅</tg-emoji> Он полностью бесплатный, вы также можете делиться им с другими людьми!</blockquote>',
        parse_mode='HTML',
        reply_markup=builder.adjust(1).as_markup()
    )


# кнопка Мои подписки
@router.callback_query(F.data == 'get_subs')
@errors_logging
async def get_subs(callback: CallbackQuery):
    tg_id = str(callback.from_user.id)
    subs_list: list[UserStats] = await remna.user_stats(tg_id=tg_id)

    if not subs_list:
        await callback.answer(
            text='У вас нет подписок!',
            cache_time=1
        )
        return

    caption = ''
    if len(subs_list) < 5:
        caption = caption.join(sub.text for sub in subs_list)

    # если подписок несколько
    if len(subs_list) > 1:
        text = "<i>Выберите подписку для управления:</i>"
        users = [sub.username for sub in subs_list]
        kb = sub_action(users=users, tg_id=tg_id)

    else:
        text = "<i>Выберите действие:</i>"
        kb = choose_action(user=subs_list[0])
    
    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption=f"{caption}{text}",
        parse_mode='HTML',
        reply_markup=kb
    )


async def _deny_access(callback: CallbackQuery) -> None:
    builder = InlineKeyboardBuilder()
    builder.button(
        text='В меню',
        callback_data='menu',
        icon_custom_emoji_id='5257963315258204021'
    )
    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption='У вас нет прав на выполнение этого действия!',
        parse_mode='HTML',
        reply_markup=builder.adjust(1).as_markup()
    )


# кнопка управления выбранной подпиской
@router.callback_query(F.data.startswith("sub_action_"))
@errors_logging
async def sub_control(callback: CallbackQuery):
    username = callback.data.removeprefix('sub_action_')
    subs_list: list[UserStats] = await remna.user_stats(username=username)

    if not subs_list or subs_list[0].tg_id != callback.from_user.id:
        await _deny_access(callback)
        return

    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption=f"{subs_list[0].text}<i>Выберите действие:</i>",
        parse_mode='HTML',
        reply_markup=choose_action(user=subs_list[0], one=False)
    )


# кнопка управления устройствами
@router.callback_query(F.data.startswith("device_"))
@errors_logging
async def device_control(callback: CallbackQuery):
    rw_id = callback.data.removeprefix('device_')

    owner_tg_id = await remna.get_tg_id_by_rw_id(rw_id)
    if owner_tg_id != callback.from_user.id:
        await _deny_access(callback)
        return

    await callback.answer(cache_time=1)

    builder = InlineKeyboardBuilder()
    builder.button(
        text='Сбросить устройства', 
        callback_data=f'delete_device_{rw_id}', 
        style='danger', 
        icon_custom_emoji_id='5260687681733533075'
    )
    builder.button(
        text='Назад', 
        callback_data='get_subs', 
        icon_custom_emoji_id='5258236805890710909'
    )

    await callback.message.edit_caption(
        caption='Если подписка не добавляется на новом устройстве или в другом приложении, нажмите <b>«Сбросить устройства»</b>\n\n'
        '<tg-emoji emoji-id="5258474669769497337">❗️</tg-emoji> Подписка <b>не пропадёт</b> на ваших устройствах, просто счётчик устройств '
        '<b>на сервере</b> обнулится, а каждое обновление подписки на разных устройствах будет засчитывать это устройство как новое.',
        parse_mode='HTML',
        reply_markup=builder.adjust(1).as_markup()
    )


# кнопка Сбросить устройства
@router.callback_query(F.data.startswith("delete_device_"))
@errors_logging
async def delete_device(callback: CallbackQuery):
    rw_id = callback.data.removeprefix('delete_device_')

    owner_tg_id = await remna.get_tg_id_by_rw_id(rw_id)
    if owner_tg_id != callback.from_user.id:
        await _deny_access(callback)
        return

    await remna.delete_devices(rw_id=rw_id)

    builder = InlineKeyboardBuilder()
    builder.button(
        text='В меню', 
        callback_data='menu', 
        icon_custom_emoji_id='5257963315258204021'
    )

    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption='Устройства успешно сброшены\n\n'
        '<tg-emoji emoji-id="5260341314095947411">✅</tg-emoji> Можете использовать подписку на других устройствах!',
        parse_mode='HTML',
        reply_markup=builder.adjust(1).as_markup()
    )


# кнопка Купить подписку. выполняется если у клиента уже есть подписка
@router.callback_query(F.data == "is_buy")
@errors_logging
async def is_buy(callback: CallbackQuery):
    builder = InlineKeyboardBuilder()

    builder.button(
        text='Мои подписки', 
        callback_data='get_subs',
        style='primary', 
        icon_custom_emoji_id='5226513232549664618'
    )
    builder.button(
        text='Купить новую', 
        callback_data='month_', 
        style='primary', 
        icon_custom_emoji_id='5258108352008823107'
    )
    builder.button(
        text='Назад', 
        callback_data='subs', 
        icon_custom_emoji_id='5258236805890710909'
    )
    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption='<b>У вас УЖЕ ЕСТЬ активные подписки!</b>\n\n'
        '<tg-emoji emoji-id="5258474669769497337">❗️</tg-emoji> Если вы хотите продлить существующую подписку, перейдите в раздел с вашими подписками',
        reply_markup=builder.adjust(1).as_markup(),
        parse_mode='HTML'
    )


def time_choose(username: str | int, active_promo: PromoModel | None = None) -> InlineKeyboardMarkup:
    """Клавиатура с выбором времени покупки/продления подписки"""
    callback = 'agreement_'
    sub_count = 1

    if username:
        callback = f'agreement_{username}:'

    if username.startswith("$"):
        sub_count = int(username.removeprefix("$"))

    builder = InlineKeyboardBuilder()

    for month, price in price_list.items():
        if price:
            base = price * sub_count
            if active_promo and active_promo.promo_type == "discount_percent":
                discounted = calc_discounted_price(base, active_promo.value)
                label = (
                    f'{month} месяц{suffix[month]} ({discounted}₽ вместо {base}₽)'
                    if discounted < base
                    else f'{month} месяц{suffix[month]} ({base}₽)'
                )
            else:
                label = f'{month} месяц{suffix[month]} ({base}₽)'

            builder.button(
                text=label,
                callback_data=f'{callback}{month}',
                icon_custom_emoji_id='5258165702707125574',
                style='success'
            )
    builder.button(
        text='Назад', 
        callback_data='subs', 
        icon_custom_emoji_id='5258236805890710909'
    )
    return builder.adjust(1).as_markup()


# продление или покупка подписки
@router.callback_query(F.data.startswith("month_"))
@errors_logging
async def renewal_month(callback: CallbackQuery):
    await callback.answer(cache_time=1)
    username = callback.data.removeprefix('month_')
    active_promo = await get_valid_active_promo(callback.from_user.id)

    promo_line = ""
    if active_promo:
        effect = format_promo_effect(active_promo.promo_type, active_promo.value)
        promo_line = f'\n\n<tg-emoji emoji-id="5323761960829862762">✨</tg-emoji> Применён промокод <b>{active_promo.code}</b> на {effect}'

    await callback.message.edit_caption(
        caption=f'<i>Выберите срок {"продления " if username else ""}подписки</i>{promo_line}',
        reply_markup=time_choose(username, active_promo=active_promo),
        parse_mode='HTML'
    )


# предварительное соглашение с пользователем перед оплатой
@router.callback_query(F.data.startswith('agreement_'))
@errors_logging
async def buy_month(callback: CallbackQuery):
    full = callback.data.removeprefix('agreement_')
    text = ''
    x = 1

    start_text = '<tg-emoji emoji-id="5258474669769497337">❗️</tg-emoji> Нажимая кнопку <b>«Перейти к оплате»</b> вы подтверждаете, что ознакомились и согласны с'
    terms_text = f'<a href="{config.telegram.terms_url}">Условиями пользования</a>'
    privacy_text = f'<a href="{config.telegram.privacy_url}">Политикой конфиденциальности</a>'
    

    if config.telegram.terms_url and config.telegram.privacy_url:
        x = 2
        text = f'{start_text} {terms_text} и {privacy_text}.\n\n'
    elif config.telegram.terms_url:
        text = f'{start_text} {terms_text}.\n\n'
    elif config.telegram.privacy_url:
        text = f'{start_text} {privacy_text}.\n\n'

    if ':' in full:
        username, month = full.split(":")
        caption = ['продление подписки', 'После оплаты подписка продлится на выбранный срок.']
        if username.startswith("$"):
            caption = ['продление подписок', 'После оплаты подписки продлятся на выбранный срок']

    else:
        caption = ['подписку', 'После оплаты вы получите ссылку на подписку и инструкцию к ней.']
        username = ''
        month = full

    active_promo = await get_valid_active_promo(callback.from_user.id)
    sub_count = int(username.removeprefix("$")) if username.startswith("$") else 1
    base_price = int(price_list[month]) * sub_count
    promo_text = ""
    if active_promo:
        if active_promo.promo_type == "discount_percent":
            final_price = calc_discounted_price(base_price, active_promo.value)
            if final_price < base_price:
                promo_text = (
                    f'<tg-emoji emoji-id="5323761960829862762">✨</tg-emoji> Промокод <b>{active_promo.code}</b> '
                    f'(-{active_promo.value}%): к оплате <b>{final_price}₽</b> вместо <s>{base_price}₽</s>\n\n'
                )
            else:
                promo_text = (
                    f'<tg-emoji emoji-id="5323761960829862762">✨</tg-emoji> Промокод <b>{active_promo.code}</b> '
                    f'(-{active_promo.value}%): к оплате <b>{final_price}₽</b> (минимум YooKassa — 10₽)\n\n'
                )
        elif active_promo.promo_type == "bonus_days":
            promo_text = (
                f'<tg-emoji emoji-id="5323761960829862762">✨</tg-emoji> Промокод <b>{active_promo.code}</b>: '
                f'<b>+{active_promo.value} {day_word(active_promo.value)}</b> после оплаты\n\n'
            )

    builder = InlineKeyboardBuilder()
    builder.button(
        text='Перейти к оплате', 
        callback_data=f'upay_{full}',
        style='success', 
        icon_custom_emoji_id='5258204546391351475'
    )
    if config.telegram.terms_url:
        builder.button(
            text='Условия пользования',
            url=config.telegram.terms_url,
            style='primary',
            icon_custom_emoji_id='5249231689695115145'
        )
    if config.telegram.privacy_url:
        builder.button(
            text='Политика конфиденциальности',
            url=config.telegram.privacy_url,
            style='primary',
            icon_custom_emoji_id='5258011929993026890'
        )
    builder.button(
        text='Назад', 
        callback_data=f'month_{username}', 
        icon_custom_emoji_id='5258236805890710909'
    )

    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption=f'Вы выбрали {caption[0]} на {month} месяц{suffix[month]}!\n\n'
        f'{promo_text}'
        f'<tg-emoji emoji-id="5260341314095947411">✅</tg-emoji> {caption[1]}\n\n{text}'
        '<i>Для продолжения нажмите кнопку <b>«Перейти к оплате»</b></i>',
        reply_markup=builder.adjust(1, x).as_markup(),
        parse_mode='HTML'
    )


# создание платежа
@router.callback_query(F.data.startswith('upay_'))
@errors_logging
async def upay(callback: CallbackQuery, bot_info):
    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption="<i>Ссылка для оплаты формируется, подождите секунду...\n</i>",
        parse_mode='HTML'
    )
    month = callback.data.removeprefix('upay_')
    user_id = callback.from_user.id
    
    username = callback.from_user.username if callback.from_user.username else str(user_id)
    remna_username = ''

    if not await database.users.get_user(user_id):
        await callback.message.edit_caption(
            caption='Произошла ошибка! Для корректной работы перезапустите бота командой /start',
            parse_mode='HTML'
        )
        return

    if ':' in month:
        remna_username, month = month.split(":")

    attached = await database.promocodes.get_user_active_promo(user_id)
    valid_promo: PromoModel | None = None
    if attached:
        valid_promo, promo_err = await database.promocodes.validate_for_user(attached.code, user_id)
        if promo_err or not valid_promo:
            await database.promocodes.detach_from_user(user_id)
            builder = InlineKeyboardBuilder()
            builder.button(
                text='Выбрать тариф',
                callback_data=f'month_{remna_username}',
                style='success',
                icon_custom_emoji_id='5258165702707125574'
            )
            builder.button(
                text='В меню',
                callback_data='menu',
                icon_custom_emoji_id='5257963315258204021'
            )
            await callback.message.edit_caption(
                caption=(
                    f'<tg-emoji emoji-id="5260412365739925015">🚫</tg-emoji> '
                    f'Промокод <b>{attached.code}</b> больше не действителен ({promo_err}) и был откреплён.\n\n'
                    'Счёт не создан. Вы можете выбрать тариф повторно.'
                ),
                reply_markup=builder.adjust(1).as_markup(),
                parse_mode='HTML'
            )
            return

    effective_return_url = config.yookassa.return_url or f"tg://resolve?domain={bot_info.username}"

    payment = await create_payment(
        user_id=user_id,
        username=username,
        month=month,
        return_url=effective_return_url,
        remna_username=remna_username,
        promo=valid_promo
    )

    builder = InlineKeyboardBuilder()
    builder.button(
        text="Оплатить", 
        url=payment,
        icon_custom_emoji_id='5258204546391351475',
        style="success"
    )
    builder.button(
        text='В меню', 
        callback_data='menu', 
        icon_custom_emoji_id='5257963315258204021'
    )

    await callback.message.edit_caption(
        caption='<i>Нажмите на кнопку для перехода на страницу оплаты</i>', 
        reply_markup=builder.adjust(1).as_markup(), 
        parse_mode='HTML'
    )


# кнопка Пробный период. Спрашивается, уверен ли пользователь
@router.callback_query(F.data == 'AYS') # are you sure (дофига англичанин, да)
@errors_logging
async def ays(callback: CallbackQuery):
    builder = InlineKeyboardBuilder()
    text = '<tg-emoji emoji-id="5258474669769497337">❗️</tg-emoji> У вас уже есть подписка, пробный период недоступен!'

    if not config.subscription.trial_days:
        text = '<tg-emoji emoji-id="5258474669769497337">❗️</tg-emoji> Пробный период сейчас недоступен!'
    elif not await remna.user_name(tg_id=str(callback.from_user.id)):
        text = f'Пробный период действует {config.subscription.trial_days} {day_word(config.subscription.trial_days)} и позволяет оценить качество наших услуг.\n\n'\
                '<tg-emoji emoji-id="5258474669769497337">❗️</tg-emoji> Он доступен только для новых пользователей и может быть активирован только один раз'
        builder.button(
            text='Активировать', 
            callback_data='test_period', 
            style='danger', 
            icon_custom_emoji_id='5323761960829862762'
        )

    builder.button(
        text='Назад', 
        callback_data='subs', 
        icon_custom_emoji_id='5258236805890710909'
    )

    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption=text,
        parse_mode='HTML',
        reply_markup=builder.adjust(1).as_markup()
    )


# выдача пробной подписки
@router.callback_query(F.data == 'test_period')
@errors_logging
async def test_period(callback: CallbackQuery, bot: Bot):
    if not config.subscription.trial_days:
        await callback.answer(text='Пробный период сейчас недоступен!', show_alert=True)
        return

    user_id = callback.from_user.id
    if user_id in _trial_in_progress:
        await callback.answer(text='Пробный период уже активируется, подождите...')
        return

    _trial_in_progress.add(user_id)
    try:
        tg_id = str(user_id)
        if await remna.user_name(tg_id=tg_id):
            await callback.answer(text='У вас уже есть подписка, пробный период недоступен!', show_alert=True)
            return

        username = callback.from_user.username if callback.from_user.username else tg_id
        sub = await remna.create_user(
            username=username, 
            tg_id=tg_id, 
            days=config.subscription.trial_days, 
            traffic=config.subscription.trial_traffic,
            device_limit=config.subscription.trial_devices,
            squad_uuid=config.subscription.trial_squad_uuid
        )

        builder = InlineKeyboardBuilder()
        builder.button(
            text='Инструкция', 
            callback_data='manual', 
            style='primary', 
            icon_custom_emoji_id='5258328383183396223'
        )
        builder.button(
            text='В меню', 
            callback_data='menu', 
            icon_custom_emoji_id='5257963315258204021'
        )
        await callback.answer(cache_time=1)
        await callback.message.edit_caption(
            caption=f"Пробный период на {config.subscription.trial_days} {day_word(config.subscription.trial_days)} активирован!\n\n"
            f"<tg-emoji emoji-id='5260416304224936047'>✅</tg-emoji> Ваша подписка:\n\n{sub}",
            parse_mode='HTML',
            reply_markup=builder.adjust(1).as_markup()
        )
        a_link = f'<a href="tg://user?id={username}">' if username.isdigit() else f'<a href="tg://resolve?domain={username}">'
        emoji = '<tg-emoji emoji-id="5258258882022612173">⌛️</tg-emoji>'

        log_text = f'{emoji} Пользователь {a_link}<b>{username}</b></a> активировал пробный период на {config.subscription.trial_days} {day_word(config.subscription.trial_days)}!'
        
        if config.telegram.log_chat_id:
            await bot.send_message(
                chat_id=config.telegram.log_chat_id,
                message_thread_id=config.telegram.log_trial_topic_id,
                text=log_text,
                parse_mode='HTML'
            )
        logger.info(f"Пробная подписка на {config.subscription.trial_days} {day_word(config.subscription.trial_days)} успешно выдана пользователю {username}")
    finally:
        _trial_in_progress.discard(user_id)