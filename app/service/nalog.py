import asyncio
import logging
import httpx
from aiogram import Bot

from lib.nalogo import Client
from lib.nalogo import UnauthorizedException

from config import config
from misc import suffix, price_list, _send_error_file


logger = logging.getLogger(__name__)
_nalogo_lock = asyncio.Lock()


async def create_simple_receipt(
    month: int,
    user_id: str,
    sub_count: int = 1,
    amount: float | int | str | None = None,
    bot: Bot | None = None
):
    """Формирует и отправляет чек в налоговую. Принимает количество месяцев подписки,
    фактическую сумму оплаты (или ищет в price_list), а также добавляет в чек TELEGRAM ID клиента"""

    client = Client(
        base_url="https://lknpd.nalog.ru/api",
        storage_path="app/service/tokens.json",
        device_id="my-device-123",
        proxy=config.nalogo.proxy
    )

    add_text = "подписки"

    if sub_count > 1:
        add_text = f"{sub_count} подписок"

    receipt_amount = amount if amount is not None else int(price_list[str(month)]) * sub_count

    for att in range(3):
        need_sleep = False
        try:
            async with _nalogo_lock:
                if not await client.get_access_token():
                    await client.create_new_access_token(config.nalogo.inn, config.nalogo.password)

                result = await client.income().create(
                    name=f"Оплата {add_text} на {month} месяц{suffix[str(month)]}. ID пользователя: {user_id}",
                    amount=receipt_amount,
                    quantity=1
                )
            logger.info(f"Удачное формирование чека на сумму {receipt_amount}. ID пользователя: {user_id}")
            return result["approvedReceiptUuid"]

        except UnauthorizedException as e:
            logger.error("Токен недействителен, получаем новый...")
            try:
                async with _nalogo_lock:
                    await client.create_new_access_token(config.nalogo.inn, config.nalogo.password)
            except Exception as auth_exc:
                logger.exception("Не удалось обновить токен ФНС")
                if att == 2:
                    await _send_error_file(
                        auth_exc,
                        bot=bot,
                        caption=f"Не удалось обновить токен ФНС (user_id={user_id}): {type(auth_exc).__name__}: {auth_exc}"
                    )
                need_sleep = True
            else:
                if att == 2:
                    await _send_error_file(
                        e,
                        bot=bot,
                        caption=f"Ошибка авторизации ФНС при формировании чека (user_id={user_id}): {e}"
                    )

        except httpx.ProxyError as e:
            logger.error("Неправильный username или пароль у прокси")
            await _send_error_file(
                e,
                bot=bot,
                caption=f"Ошибка прокси ФНС (user_id={user_id}, сумма={receipt_amount}): {e}"
            )
            break

        except httpx.ReadTimeout as e:
            logger.warning(
                f"Таймаут при формировании чека на сумму {receipt_amount}. "
                f"ID пользователя: {user_id}. Статус чека неизвестен"
            )
            await _send_error_file(
                e,
                bot=bot,
                caption=f"Таймаут при формировании чека ФНС (user_id={user_id}, сумма={receipt_amount}). Статус чека неизвестен"
            )
            break
        
        except Exception as e:
            logger.exception(f"Ошибка при формировании чека, попытка {att + 1}/3")
            if att == 2:
                await _send_error_file(
                    e,
                    bot=bot,
                    caption=f"Не удалось сформировать чек ФНС после 3 попыток (user_id={user_id}, сумма={receipt_amount}): {type(e).__name__}: {e}"
                )
            need_sleep = True

        if need_sleep and att < 2:
            await asyncio.sleep(2)

    return None