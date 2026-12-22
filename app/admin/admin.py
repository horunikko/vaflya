import logging

from aiogram import F, Router, Bot
from aiogram.types import CallbackQuery, Message, FSInputFile, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext

from service.remna import remna
from misc import sub_action, get_random_photo, errors_logging, send_to_user
from admin.misc import notification_kb
from database import database

from config import config

router = Router()
logger = logging.getLogger(__name__)


@router.callback_query(F.data.startswith("admin_stop_"))
@errors_logging
async def admin_stop(callback: CallbackQuery):
    uuid: str = callback.data.removeprefix("admin_stop_")
    caption = '<b>— — Отключение подписки — —</b>\n\n\n'\
        '<tg-emoji emoji-id="5258474669769497337">❗️</tg-emoji> Безопасная остановка подписки у пользователя. '\
        'После отключения подписки пользователь не сможет пользоваться подпиской до того, как вы её не включите снова\n\n\n'\
        '<i>Если вы желаете отключить подписку, нажмите соответствующую кнопку</i>'

    builder = InlineKeyboardBuilder()

    builder.button(
        text='Отключить',
        callback_data=f'admin_disable_{uuid}',
        style='danger', 
        icon_custom_emoji_id='5258389041006518073'
    )
    builder.button(
        text='Назад',
        callback_data=f'admin_sub_action_{uuid}',
        icon_custom_emoji_id='5258236805890710909'
    )
    
    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption=caption,
        parse_mode='HTML',
        reply_markup=builder.adjust(1).as_markup()
    )


@router.callback_query(F.data.startswith("admin_disable_"))
@errors_logging
async def admin_disable(callback: CallbackQuery, bot: Bot):
    uuid: str = callback.data.removeprefix("admin_disable_")
    admin_username = callback.from_user.username if callback.from_user.username else callback.from_user.id

    telegram_id, username = await remna.disable_user(uuid)
    caption = '<b>— — Отключение подписки — —</b>\n\n\n'\
        f'<tg-emoji emoji-id="5260416304224936047">✅</tg-emoji> Подписка {username} была успешно приостановлена!'

    builder = InlineKeyboardBuilder()
    builder.button(
        text='В меню', 
        callback_data='admin_menu',
        icon_custom_emoji_id='5258236805890710909'
    )

    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption=caption,
        parse_mode='HTML',
        reply_markup=builder.adjust(1).as_markup()
    )

    text = '<b>— — Уведомление — —</b>\n\n\n'\
        f'<tg-emoji emoji-id="5258474669769497337">❗️</tg-emoji> Ваша подписка {username} была приостановлена! По возникшим вопросам обращайтесь в тех поддержку!'
    
    await send_to_user(bot=bot, user=telegram_id, text=text, kb=notification_kb())
    logger.info(f"Подписка {username} была успешно приостановлена админом {admin_username}!")


@router.callback_query(F.data.startswith("admin_data_"))
@errors_logging
async def admin_data(callback: CallbackQuery, bot: Bot):
    await callback.answer("Функция в разработке", show_alert=True)


@router.callback_query(F.data.startswith("admin_devices_"))
@errors_logging
async def admin_devices(callback: CallbackQuery, bot: Bot):
    await callback.answer("Функция в разработке", show_alert=True)


@router.callback_query(F.data.startswith("admin_traffic_"))
@errors_logging
async def admin_traffic(callback: CallbackQuery, bot: Bot):
    await callback.answer("Функция в разработке", show_alert=True)


@router.callback_query(
    (F.data == "admin_promocodes")
    | F.data.startswith("admin_bulk_actions_")
    | F.data.startswith("admin_config_")
)
@errors_logging
async def admin_wip(callback: CallbackQuery):
    await callback.answer("Раздел в разработке", show_alert=True)