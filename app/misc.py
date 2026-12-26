import os
import random
import logging
import traceback
from functools import wraps
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup, FSInputFile, BufferedInputFile, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

from config import config


logger = logging.getLogger(__name__)


class UserStats(BaseModel):
    """Класс типизации ответов статистики пользователя"""
    username: str
    rw_id: int
    expire_time: str | int
    devices: str | int
    text: str
    tg_id: int | None = None


async def _send_error_file(exc: Exception, bot: Bot | None, caption: str) -> None:
    """Отправляет traceback как .txt файл в чат с логами"""
    if not config.telegram.log_chat_id or bot is None:
        return

    tb_text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    file = BufferedInputFile(tb_text.encode("utf-8"), filename="error.txt")

    try:
        await bot.send_document(
            chat_id=config.telegram.log_chat_id,
            message_thread_id=config.telegram.log_errors_topic_id,
            document=file,
            caption=caption[:1024]
        )
    except Exception:
        logger.error("Не удалось отправить файл с ошибкой", exc_info=True)


def errors_logging(func):
    @wraps(func)
    async def wrapper(*args, **kwargs):

        try:
            return await func(*args, **kwargs)

        except TelegramForbiddenError:
            logger.error("Пользователь заблокировал бота")
            return

        except TelegramBadRequest as e:
            if "message is not modified" in str(e):
                return
            else:
                logger.error("Произошла непредвиденная ошибка:", exc_info=True)
                bot_instance = kwargs.get("bot") or (getattr(args[0], "bot", None) if args else None)
                await _send_error_file(e, bot=bot_instance, caption=f"Ошибка в {func.__name__}: {type(e).__name__}: {e}")

        except Exception as e:
            logger.error("Произошла непредвиденная ошибка:", exc_info=True)
            bot_instance = kwargs.get("bot") or (getattr(args[0], "bot", None) if args else None)
            await _send_error_file(e, bot=bot_instance, caption=f"Ошибка в {func.__name__}: {type(e).__name__}: {e}")

    return wrapper


def inline_start(user_id: str | int = None) -> InlineKeyboardMarkup:
    """Возвращает клавиатуру на странице главного меню"""
    builder = InlineKeyboardBuilder()

    builder.button(
        text='Подписки',
        callback_data='subs',
        style='success',
        icon_custom_emoji_id="5226513232549664618"
    )
    builder.button(
        text='Бонусная система',
        callback_data='bonus_system',
        style='primary',
        icon_custom_emoji_id='5258165702707125574'
    )
    if info_kb:
        builder.button(
            text='Информация',
            callback_data='info_menu',
            style='danger',
            icon_custom_emoji_id='5258503720928288433'
        )
    if user_id in config.telegram.admin_ids:
        builder.button(
            text='Админ панель',
            callback_data='admin_menu',
            style='danger',
            icon_custom_emoji_id='5258096772776991776'
        )
        
    return builder.adjust(1).as_markup()


def choose_action(
    user: UserStats,
    one: bool | None = True
) -> InlineKeyboardMarkup:
    """Возвращает клавиатуру с выбором Продлить/Устройства/Назад.
    Вызывается только с выводом информации о подписке пользователя.
    Значение one (количество подписок) определяет, вернётся ли пользователь
    в главное меню, либо в меню выбора подписок"""

    builder = InlineKeyboardBuilder()

    x, y = 1, 1
    back_callback = "subs"
    if one:
        builder.button(
            text='Новая подписка', 
            callback_data="is_buy",
            style='success', 
            icon_custom_emoji_id='5258362837411045098'
        )
        back_callback = "menu"
        x += 1

    builder.button(
        text='Продлить',
        callback_data=f'month_{user.username}',
        style='success',
        icon_custom_emoji_id='5258419835922030550'
    )
    builder.button(
        text='Устройства',
        callback_data=f'device_{user.rw_id}',
        style='primary',
        icon_custom_emoji_id='5258508428212445001'
    )

    if any(instruction.values()):
        y = 2
        builder.button(
            text='Инструкция',
            callback_data='manual',
            style='primary',
            icon_custom_emoji_id='5258328383183396223'
        )

    builder.button(
        text='Назад',
        callback_data=back_callback,
        icon_custom_emoji_id='5258236805890710909'
    )

    return builder.adjust(x, y).as_markup()


def sub_action(users: list[str], tg_id: int | str, admin: bool | None = False) -> InlineKeyboardMarkup:
    """Возвращает клавиатуру для выбора подписок, с которой пользователь будет взаимодействовать"""
    builder = InlineKeyboardBuilder()

    for username in users:
        builder.button(
            text=username,
            callback_data=f"{'admin_' if admin else ''}sub_action_{username}",
            style='primary',
            icon_custom_emoji_id='5260399854500191689'
        )
    total_users = len(users)
    count = total_users - 2

    if not admin:
        builder.button(
            text='Новая подписка', 
            callback_data="is_buy",
            style='success', 
            icon_custom_emoji_id='5258362837411045098'
        )
    builder.button(
        text="Массовые действия" if admin else "Продлить все",
        callback_data=f"admin_bulk_actions_{tg_id}" if admin else f"month_${total_users}",
        style='success',
        icon_custom_emoji_id='5258513401784573443'
    )
    builder.button(
        text="В меню",
        callback_data="admin_menu" if admin else "menu",
        icon_custom_emoji_id='5257963315258204021'
    )

    rows = [2]
    
    while count > 0:
        rows.append(2 if count >= 2 else 1)
        count -= 2

    rows.extend([1, 1] if admin else [2, 1])

    return builder.adjust(*rows).as_markup()


async def send_to_user(bot: Bot, user: int | str, text: str, kb: InlineKeyboardMarkup):
    """Функция отправки юзеру сообщения по его айди, тексту и клавиатуре"""
    try:
        photo_path = get_random_photo()
        photo = get_photo_input(photo_path)
        try:
            sent = await bot.send_photo(
                chat_id=str(user),
                photo=photo,
                caption=text,
                reply_markup=kb,
                parse_mode='HTML'
            )
        except TelegramBadRequest:
            if not isinstance(photo, str):
                raise
            _photo_file_id_cache.pop((photo_path, os.path.getmtime(photo_path)), None)
            photo = FSInputFile(photo_path)
            sent = await bot.send_photo(
                chat_id=str(user),
                photo=photo,
                caption=text,
                reply_markup=kb,
                parse_mode='HTML'
            )
        if isinstance(photo, FSInputFile):
            cache_photo_file_id(photo_path, sent)

    except TelegramForbiddenError:
        logger.info(f"Пользователь {user} заблокировал бота")

    except TelegramBadRequest as e:
        if 'chat not found' in str(e):
            logger.info(f"Чат с айди {user} не существует!")
        else:
            logger.exception(f"Непредвиденная ошибка при отправке сообщения пользователю {user}")

    except Exception:
        logger.exception(f"Непредвиденная ошибка при отправке сообщения пользователю {user}")


def day_word(days: int, iskl: bool | None = None) -> str:
    """Возвращает правильное склонение слова 'день'"""

    days = abs(days) % 100
    last = days % 10

    if 11 <= days <= 14:
        return "дней"

    if last == 1:
        if iskl:
            return "дня"
        return "день"

    if 2 <= last <= 4:
        return "дня"

    return "дней"


MSK_TZ = timezone(timedelta(hours=3))


def calc_discounted_price(base_price: int, discount_percent: int) -> int:
    """Вычисляет итоговую цену со скидкой (не ниже минимальной суммы YooKassa — 10₽)"""
    return max(10, round(base_price * (100 - discount_percent) / 100))


def format_promo_effect(promo_type: str, value: int) -> str:
    """Человекочитаемое описание эффекта промокода"""
    if promo_type == "discount_percent":
        return f"скидку <b>{value}%</b>"
    if promo_type == "bonus_days":
        return f"<b>+{value} {day_word(value)}</b> к оплате"
    if promo_type == "gift_days":
        return f"<b>+{value} {day_word(value)}</b> к подпискам"
    return str(value)


def format_promo_short(promo_type: str, value: int) -> str:
    """Короткое описание эффекта промокода для кнопок"""
    if promo_type == "discount_percent":
        return f"-{value}%"
    if promo_type == "bonus_days":
        return f"+{value}д к опл."
    if promo_type == "gift_days":
        return f"+{value}д"
    return str(value)


def format_msk_dt(iso_utc: str | None) -> str:
    """Конвертирует ISO-дату в UTC в строку по МСК (UTC+3)"""
    if not iso_utc:
        return "Бессрочный"
    dt = datetime.fromisoformat(iso_utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(MSK_TZ).strftime("%d.%m.%Y %H:%M МСК")


_photos_dir_cache: tuple[float, list[str]] | None = None


def get_random_photo() -> str:
    """Возвращает путь случайного файла из папки photos (с кэшированием списка по mtime директории)"""
    global _photos_dir_cache
    photos_dir = "app/menu_photos"
    allowed_ext = (".png", ".jpg", ".jpeg", ".webp")

    if not os.path.isdir(photos_dir):
        logger.error("Для работы бота обязательна картинка!")
        raise FileNotFoundError("Для работы бота обязательна картинка!")

    dir_mtime = os.path.getmtime(photos_dir)
    if _photos_dir_cache is not None and _photos_dir_cache[0] == dir_mtime:
        files = _photos_dir_cache[1]
    else:
        files = [
            photo for photo in os.listdir(photos_dir)
            if photo.lower().endswith(allowed_ext) and os.path.isfile(os.path.join(photos_dir, photo))
        ]
        _photos_dir_cache = (dir_mtime, files)

    if not files:
        logger.error("Для работы бота обязательна картинка!")
        raise FileNotFoundError("Для работы бота обязательна картинка!")

    file = random.choice(files)
    return os.path.join(photos_dir, file)


_photo_file_id_cache: dict[tuple[str, float], str] = {}


def get_photo_input(path: str) -> str | FSInputFile:
    """Возвращает закэшированный Telegram file_id или FSInputFile для загрузки"""
    key = (path, os.path.getmtime(path))
    cached = _photo_file_id_cache.get(key)
    if cached:
        return cached
    return FSInputFile(path)


def cache_photo_file_id(path: str, sent_message) -> None:
    """Сохраняет Telegram file_id отправленного фото в кэш"""
    if sent_message and getattr(sent_message, "photo", None):
        key = (path, os.path.getmtime(path))
        _photo_file_id_cache[key] = sent_message.photo[-1].file_id


async def answer_menu_photo(
    message: Message,
    caption: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    parse_mode: str = "HTML"
):
    """Отправляет случайное фото меню с кэшированием Telegram file_id"""
    photo_path = get_random_photo()
    photo = get_photo_input(photo_path)
    try:
        sent = await message.answer_photo(
            photo=photo,
            caption=caption,
            parse_mode=parse_mode,
            reply_markup=reply_markup
        )
    except TelegramBadRequest:
        if not isinstance(photo, str):
            raise
        _photo_file_id_cache.pop((photo_path, os.path.getmtime(photo_path)), None)
        photo = FSInputFile(photo_path)
        sent = await message.answer_photo(
            photo=photo,
            caption=caption,
            parse_mode=parse_mode,
            reply_markup=reply_markup
        )
    if isinstance(photo, FSInputFile):
        cache_photo_file_id(photo_path, sent)
    return sent


def read_file(file: str) -> str | None:
    """Функция чтения файла"""
    try:
        with open(file, "r", encoding="utf-8") as f:
            text = f.read()

            if not text.strip():
                logger.info(f"Файл {file} пуст, не используем его")
                return None
            
            return text
        
    except FileNotFoundError:
        logger.info(f"Отсутствует файл {file}")
        return None


def if_info(info_text) -> InlineKeyboardMarkup | None:
    """Создание клавиатуры для главного меню"""
    kb_builder = InlineKeyboardBuilder()

    if any(instruction.values()):
        kb_builder.button(
            text='Инструкция',
            callback_data='manual',
            style='primary', 
            icon_custom_emoji_id='5258328383183396223'
        )
    else:
        logger.info("Кнопка 'Инструкция' отключена")

    if info_text:
        kb_builder.button(
            text='О сервисе',
            callback_data='info', 
            style='primary', 
            icon_custom_emoji_id='5258503720928288433'
        )
    else:
        logger.info("Кнопка 'О сервисе' отключена")

    if config.telegram.proxy:
        kb_builder.button(
            text='ТГ Прокси', 
            callback_data='proxy', 
            style='primary', 
            icon_custom_emoji_id='5258073068852485953'
        )
    
    if config.telegram.support_link:
        kb_builder.button(
            text='Поддержка',
            url=config.telegram.support_link,
            icon_custom_emoji_id='5316727448644103237',
            style='success'
        )
    else:
        logger.info("Кнопка 'Поддержка' отключена")
    
    if config.telegram.channel_link:
        kb_builder.button(
            text='ТГ канал', 
            url=config.telegram.channel_link, 
            icon_custom_emoji_id='5260268501515377807', 
            style='danger'
        )
    else:
        logger.info("Кнопка 'ТГ канал' отключена")
    
    x = len(list(kb_builder.buttons))
    if not x:
        return None

    kb_builder.button(
        text='В меню', 
        callback_data='menu', 
        icon_custom_emoji_id='5257963315258204021'
    )
    rows = [2] * (x // 2) + ([1] if x % 2 else []) + [1]
    return kb_builder.adjust(*rows).as_markup()


suffix = {
    "1": "",
    "3": "а",
    "6": "ев",
    "12": "ев",
    "24": "а",
    1: "",
    3: "а",
    6: "ев",
    12: "ев",
    24: "а"
}

price_list = {
    "1": config.price.one,
    "3": config.price.three, 
    "6": config.price.six,
    "12": config.price.twelve,
    "24": config.price.twenty_four
}

instruction = {
    "android": read_file("app/texts/instruction_android.txt"),
    "ios": read_file("app/texts/instruction_ios.txt"),
    "windows": read_file("app/texts/instruction_windows.txt"),
    "linux": read_file("app/texts/instruction_linux.txt")
}

info_text = read_file("app/texts/info.txt")
info_kb = if_info(info_text)