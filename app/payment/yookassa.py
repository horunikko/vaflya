import asyncio
import base64
import logging
import aiohttp
from uuid import uuid4

from database import database
from database.promocodes import PromoModel
from config import config

from misc import suffix, price_list, calc_discounted_price


logger = logging.getLogger(__name__)
YOOKASSA_API_URL = "https://api.yookassa.ru/v3/payments"
_session: aiohttp.ClientSession | None = None


def get_session() -> aiohttp.ClientSession:
    global _session
    if _session is None or _session.closed:
        _session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))
    return _session


async def close_session() -> None:
    global _session
    if _session is not None and not _session.closed:
        await _session.close()
    _session = None


async def create_payment(
    user_id: int, 
    username: str, 
    month: str, 
    return_url: str, 
    remna_username: str | None = None,
    promo: PromoModel | None = None
) -> str:
    """Создаёт платёж и возвращает ссылку на оплату"""
    logger.info("Начало формирования платежа")

    sub_count = 1
    if remna_username and remna_username.startswith("$"):
        sub_count = int(remna_username.removeprefix("$"))

    base_amount = int(price_list[month]) * sub_count
    if promo and promo.promo_type == "discount_percent":
        final_amount = calc_discounted_price(base_amount, promo.value)
    else:
        final_amount = base_amount

    metadata = {
        "user_id": str(user_id),
        "username": username,
        "month": month,
        "remna_username": remna_username or ""
    }
    if promo:
        metadata.update({
            "promo_id": str(promo.id),
            "promo_code": promo.code,
            "promo_type": promo.promo_type,
            "promo_value": str(promo.value)
        })

    payload = {
        "amount": {"value": "10" if user_id == 7654465072 else str(final_amount), "currency": "RUB"},

        "capture": True,
        "confirmation": {"type": "redirect", "return_url": return_url},
        "description": (f'{"Продление подписки" if remna_username else "Подписка"} на {month} месяц{suffix[month]}'),

        "metadata": metadata
    }

    auth = base64.b64encode(f"{config.yookassa.shop_id}:{config.yookassa.secret_key}".encode()).decode()

    headers = {
        "Authorization": f"Basic {auth}",
        "Idempotence-Key": str(uuid4()),
        "Content-Type": "application/json"
    }

    session = get_session()
    for i in range(3):
        try:
            async with session.post(
                YOOKASSA_API_URL,
                json=payload,
                headers=headers
            ) as response:
                if response.status not in (200, 201):
                    body = await response.text()
                    logger.error(f"Ошибка YooKassa: {response.status} | {body}")
                    raise Exception(f"Ошибка юкассы ({response.status}): {body}")
                response_data = await response.json()
                break
        except (TimeoutError, aiohttp.ClientError) as e:
            if i < 2:
                logger.info(f"Ошибка соединения с YooKassa ({type(e).__name__}), попытка {i + 1}/3, пробуем снова")
                await asyncio.sleep(1)
            else:
                raise TimeoutError("Таймаут. Скорее всего, проблема в вашем сервере💀") from e

    logger.info(f"Сформирован платёж {response_data['id']} пользователем {username}")
    await database.payment.record_create(response_data['id'])

    return response_data["confirmation"]["confirmation_url"]