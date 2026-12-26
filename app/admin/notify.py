import logging
import asyncio

from aiogram import F, Router, Bot
from aiogram.types import CallbackQuery, Message
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext

from admin.misc import admin_back
from misc import errors_logging
from database import database

#from config import config

router = Router()
logger = logging.getLogger(__name__)


class NotifyText(StatesGroup):
    waiting_notify = State()


def notify_confirm():
    """Клавиатура для подтверждения уведомлений"""
    builder = InlineKeyboardBuilder()

    builder.button(
        text='Отправить',
        callback_data="admin_notify_confirm",
        icon_custom_emoji_id='5258215850745275216',
        style='success'
    )
    builder.button(
        text='В меню',
        callback_data='admin_menu_no_caption',
        icon_custom_emoji_id='5258236805890710909'
    )
    return builder.adjust(1).as_markup()


@router.callback_query(F.data == 'admin_notify')
@errors_logging
async def admin_notify(callback: CallbackQuery, state: FSMContext):
    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption="Скиньте сообщение, которое хотите разослать пользователям",
        reply_markup=admin_back(),
        parse_mode='HTML'
    )
    await state.set_state(NotifyText.waiting_notify)


@router.message(NotifyText.waiting_notify)
@errors_logging
async def admin_notify_text(message: Message, state: FSMContext):
    await state.update_data(
        notify_chat_id=message.chat.id,
        notify_message_id=message.message_id
    )

    await message.answer(
        "Нажмите на кнопку ниже, чтобы отправить всем сообщение выше.",
        reply_markup=notify_confirm()
    )


async def _copy_with_retry(bot: Bot, tg_id: int, chat_id: int, message_id: int) -> None:
    """Копирует сообщение, при flood control ждёт и повторяет до 3 раз."""
    for attempt in range(3):
        try:
            await bot.copy_message(chat_id=tg_id, from_chat_id=chat_id, message_id=message_id)
            return
        except TelegramRetryAfter as e:
            if attempt == 2:
                raise
            await asyncio.sleep(e.retry_after + 0.1)


@router.callback_query(F.data == "admin_notify_confirm")
@errors_logging
async def notify_confirm_handler(callback: CallbackQuery, state: FSMContext, bot: Bot):
    data = await state.get_data()

    chat_id = data.get("notify_chat_id")
    message_id = data.get("notify_message_id")

    my_id = callback.from_user.id

    if not chat_id or not message_id:
        await callback.answer("Сообщение не найдено!", show_alert=True)
        return

    await callback.answer(cache_time=1)
    await callback.message.edit_text(text="Рассылка запущена!")
    logger.info("Начинаем рассылку")

    sent = 0
    blocked = 0
    failed = 0

    async for tg_id in database.users.iter_payed_user_ids():
        if tg_id == my_id:
            continue
        try:
            await _copy_with_retry(bot, tg_id, chat_id, message_id)
            sent += 1

        except TelegramForbiddenError:
            blocked += 1
            logger.info(f"Пользователь {tg_id} заблокировал бота")

        except Exception as e:
            failed += 1
            logger.error(f"Ошибка рассылки пользователю {tg_id}: {e}")

        await asyncio.sleep(0.05)

    await state.clear()

    await callback.message.edit_text(
        text=(
            "Рассылка завершена!\n\n"
            f"Доставлено: <b>{sent}</b>\n"
            f"Заблокировали бота: <b>{blocked}</b>\n"
            f"Ошибки: <b>{failed}</b>"
        ),
        parse_mode="HTML",
        reply_markup=admin_back(has_caption=False)
    )