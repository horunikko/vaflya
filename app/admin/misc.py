import logging

from aiogram import F, Router
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import config

router = Router()
logger = logging.getLogger(__name__)


def notification_kb() -> InlineKeyboardMarkup:
    """Клавиатура для уведомлений пользователя"""
    builder = InlineKeyboardBuilder()

    if config.telegram.support_link:
        builder.button(
            text='Поддержка',
            url=config.telegram.support_link,
            icon_custom_emoji_id='5316727448644103237',
            style='primary'
        )
    
    builder.button(
        text='В меню', 
        callback_data='menu',
        icon_custom_emoji_id='5257963315258204021'
    )

    return builder.adjust(1).as_markup()


def admin_back(has_caption: bool = True):
    builder = InlineKeyboardBuilder()
    
    if not has_caption:
        builder.button(
            text='В меню',
            callback_data='admin_menu_no_caption',
            icon_custom_emoji_id='5258236805890710909'
        )
        return builder.adjust(1).as_markup()

    builder.button(
        text='В меню', 
        callback_data='admin_menu',
        icon_custom_emoji_id='5258236805890710909'
    )
    return builder.adjust(1).as_markup()