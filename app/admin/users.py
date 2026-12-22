import logging

from aiogram import F, Router, Bot
from aiogram.types import CallbackQuery, Message, FSInputFile, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext

from service.remna import remna
from admin.misc import notification_kb, admin_back
from misc import sub_action, answer_menu_photo, errors_logging, send_to_user, UserStats
from database import database

from config import config

router = Router()
logger = logging.getLogger(__name__)


class AdminStates(StatesGroup):
    waiting_for_user = State()


@router.callback_query(F.data == 'admin_users')
@errors_logging
async def admin_user(callback: CallbackQuery, state: FSMContext):
    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption='Введите юзернейм или id пользователя для поиска его подписок',
        reply_markup=admin_back(),
        parse_mode='HTML'
    )
    await state.set_state(AdminStates.waiting_for_user)


def admin_action(
    user: UserStats
) -> InlineKeyboardMarkup:
    """Клавиатура выбора действий для юзера"""
    
    builder = InlineKeyboardBuilder()

    builder.button(
        text='Дата истечения',
        callback_data=f'admin_data_{user.username}',
        style='success', 
        icon_custom_emoji_id='5258105663359294787'
    )
    builder.button(
        text='Устройства',
        callback_data=f'admin_devices_{user.rw_id}',
        style='primary', 
        icon_custom_emoji_id='5258508428212445001'
    )
    builder.button(
        text='Трафик',
        callback_data=f'admin_traffic_{user.rw_id}',
        style='primary', 
        icon_custom_emoji_id='5258336354642697821'
    )
    builder.button(
        text='Остановить',
        callback_data=f'admin_stop_{user.username}',
        style='danger', 
        icon_custom_emoji_id='5260249440450520061'
    )
    builder.button(
        text='Удалить',
        callback_data=f'admin_delete_{user.username}',
        style='danger', 
        icon_custom_emoji_id='5258389041006518073'
    )
    builder.button(
        text='Назад',
        callback_data='admin_users', 
        icon_custom_emoji_id='5258236805890710909'
    )
    return builder.adjust(1, 2, 2).as_markup()


# поиск пользователя
@router.message(AdminStates.waiting_for_user)
@errors_logging
async def admin_sub(message: Message, state: FSMContext):
    value: str = message.text.strip()
    subs_list = None

    if not value.isdigit():
        value = await database.users.get_telegram_id(value.replace('@', '').lower())

    if not value:
        await message.answer(
            text='Пользователь с таким юзернеймом не найден',
            reply_markup=admin_back(has_caption=False)
        )
        return


    subs_list: list[UserStats] = await remna.user_stats(tg_id=value)

    if not subs_list:
        await message.answer(
            text="У данного пользователя никогда не было подписок",
            reply_markup=admin_back(has_caption=False)
        )
        return


    caption = ''
    if len(subs_list) < 5:
        caption = caption.join(sub.text for sub in subs_list)
    
    usernames: str = [sub.username for sub in subs_list]

    # если подписок несколько
    if len(subs_list) > 1:
        text = "<i>Выберите подписку для управления:</i>"
        users = [sub.username for sub in subs_list]
        kb = sub_action(users=users, tg_id=value, admin=True)

    else:
        text = "<i>Выберите действие:</i>"
        kb = admin_action(usernames[0])

    await answer_menu_photo(
        message,
        caption=f"{caption}{text}",
        parse_mode='HTML',
        reply_markup=kb
    )

    await state.clear()


# кнопка управления выбранной подпиской
@router.callback_query(F.data.startswith("admin_sub_action_"))
@errors_logging
async def admin_subs(callback: CallbackQuery):
    username = callback.data.removeprefix('admin_sub_action_')
    sub_list: list[UserStats] = await remna.user_stats(username=username)

    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption=f"{sub_list[0].text}<i>Выберите действие:</i>",
        parse_mode='HTML',
        reply_markup=admin_action(sub_list[0])
    )


# полное удаление подписки пользователя
@router.callback_query(F.data.startswith("admin_delete_"))
@errors_logging
async def admin_delete(callback: CallbackQuery):
    username: str = callback.data.removeprefix("admin_delete_")
    caption = '<tg-emoji emoji-id="5258474669769497337">❗️</tg-emoji> вы <b>уверены</b>, что хотите удалить эту подписку? '\
        'Данное действие <b>необратимо</b>. Пользователь получит уведомление после удаление его подписки\n\n'\
        '<i>Если вы точно уверены в своём решении, нажмите соответствующую кнопку</i>'

    builder = InlineKeyboardBuilder()

    builder.button(
        text='Удалить',
        callback_data=f'admin_purge_delete_{username}',
        style='danger', 
        icon_custom_emoji_id='5258389041006518073'
    )
    builder.button(
        text='Назад',
        callback_data=f'admin_sub_action_{username}',
        icon_custom_emoji_id='5258236805890710909'
    )
    
    await callback.answer(cache_time=1)
    await callback.message.edit_caption(
        caption=caption,
        parse_mode='HTML',
        reply_markup=builder.adjust(1).as_markup()
    )


# удаление подписки
@router.callback_query(F.data.startswith("admin_purge_delete_"))
@errors_logging
async def admin_purge_delete(callback: CallbackQuery, bot: Bot):
    username: str = callback.data.removeprefix("admin_purge_delete_")
    admin_username = callback.from_user.username if callback.from_user.username else callback.from_user.id

    telegram_id = await remna.delete_user(username)
    caption = f'<tg-emoji emoji-id="5260416304224936047">✅</tg-emoji> Подписка {username} была успешно удалена!'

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

    text = f'<tg-emoji emoji-id="5258474669769497337">❗️</tg-emoji> Ваша подписка {username} была удалена. По возникшим вопросам обращайтесь в тех поддержку'

    await send_to_user(bot=bot, user=telegram_id, text=text, kb=notification_kb())
    logger.info(f"Подписка {username} была успешно удалена админом {admin_username}!")