import logging

from aiogram import Router, F
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.fsm.context import FSMContext
from aiogram.types import FSInputFile
from aiogram.types import CallbackQuery

from . import admin, config as admin_config, misc, users, notify
from config import config
from handlers.misc import errors_logging, get_random_photo

router = Router()
router.message.filter(F.from_user.id.in_(config.telegram.admin_ids))
router.callback_query.filter(F.from_user.id.in_(config.telegram.admin_ids))
logger = logging.getLogger(__name__)


router.include_routers(
    admin.router,
    admin_config.router,
    misc.router,
    users.router,
    notify.router
)

def admin_kb():
    builder = InlineKeyboardBuilder()
    builder.button(
        text='Управление пользователями', 
        callback_data='admin_users', 
        icon_custom_emoji_id='5226513232549664618',
        style='success'
    )
    builder.button(
        text='Уведомление пользователям',
        callback_data='admin_notify',
        icon_custom_emoji_id='5258073068852485953',
        style='primary'
    )

    builder.button(
        text='Конфиг бота',
        callback_data='admin_config',
        icon_custom_emoji_id='5258096772776991776',
        style='primary'
    )
    builder.button(
        text='Промокоды',
        callback_data='admin_promocodes',
        icon_custom_emoji_id='5258204546391351475',
        style='primary'
    )

    builder.button(
        text='В меню',
        callback_data='menu', 
        icon_custom_emoji_id='5257963315258204021'
    )
    return builder.adjust(1, 1, 2).as_markup()


@router.callback_query(F.data == 'admin_menu')
@errors_logging
async def admin_menu(callback: CallbackQuery, state: FSMContext):
    await state.clear()

    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption='<i>Выберите действие кнопками ниже</i>',
        reply_markup=admin_kb(),
        parse_mode='HTML'
    )


@router.callback_query(F.data == 'admin_menu_no_caption')
@errors_logging
async def admin_menu(callback: CallbackQuery, state: FSMContext):
    await state.clear()

    await callback.answer(cache_time=1)
    await callback.message.delete()

    await callback.message.answer_photo(
        photo=FSInputFile(get_random_photo()),
        caption='<i>Выберите действие кнопками ниже</i>',
        reply_markup=admin_kb(),
        parse_mode='HTML'
    )