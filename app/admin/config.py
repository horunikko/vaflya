import logging

from aiogram import F, Router, Bot
from aiogram.types import CallbackQuery, Message, FSInputFile, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext

from service.remna import remna
from misc import sub_action, get_random_photo, errors_logging, send_to_user
from database import database

from config import config as global_config

router = Router()
logger = logging.getLogger(__name__)


@router.callback_query(F.data == 'admin_config')
@errors_logging
async def admin_menu(callback: CallbackQuery, state: FSMContext):
    await state.clear()

    builder = InlineKeyboardBuilder()
    builder.button(
        text='Подключение к Remnawave',
        callback_data='admin_config_remna',
        icon_custom_emoji_id='5258073068852485953',
        style='success'
    )
    builder.button(
        text='ТГ бот', 
        callback_data='admin_config_tg', 
        icon_custom_emoji_id='5226513232549664618',
        style='success'
    )
    builder.button(
        text='Подписка',
        callback_data='admin_config',
        icon_custom_emoji_id='5258096772776991776',
        style='primary'
    )
    builder.button(
        text='ЮКасса',
        callback_data='admin_config_yookassa',
        icon_custom_emoji_id='5258204546391351475',
        style='success'
    )
    builder.button(
        text='Цены',
        callback_data='admin_config_price',
        icon_custom_emoji_id='5258204546391351475',
        style='primary'
    )
    builder.button(
        text='Налоговая',
        callback_data='admin_config_nalogo',
        icon_custom_emoji_id='5258204546391351475',
        style='primary'
    )

    builder.button(
        text='В меню',
        callback_data='admin_menu', 
        icon_custom_emoji_id='5257963315258204021'
    )
    builder.adjust(1, 2, 2, 1, 1).as_markup()

    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption='Какие настройки будем менять?',
        reply_markup=builder.adjust(1, 2, 2, 1, 1).as_markup(),
        parse_mode='HTML'
    )