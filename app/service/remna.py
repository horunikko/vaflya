import asyncio
import logging
from datetime import datetime, timedelta, timezone
import httpx
from remnawave import RemnawaveSDK
from remnawave.models import CreateUserBodyDto, UpdateUserBodyDto, DeleteUserAllHwidDeviceRequestDto, UserResponseDto
from remnawave.exceptions.general import NotFoundError, UnauthorizedError

from config import config
from database import database

from misc import UserStats

logger = logging.getLogger(__name__)


INF = '<tg-emoji emoji-id="5271934788037517525">♾️</tg-emoji>'

TRAFFIC_STRATEGY_LABELS = {
    "DAY": "день",
    "WEEK": "неделю",
    "MONTH": "месяц",
    "MONTH_ROLLING": "месяц (от создания подписки)",
}

def _emoji(emoji_id: str, fallback: str) -> str:
    return f'<tg-emoji emoji-id="{emoji_id}">{fallback}</tg-emoji>'


def _to_gb(value: int) -> float:
    return round(value / 1024 ** 3, 2)


class Remnawave:
    def __init__(self, token, panel_url):
        self.token = token
        self.panel_url = panel_url
        self.hwid_limit = None

        self.sdk = RemnawaveSDK(
            base_url=self.panel_url, 
            token=self.token
        )


    async def close(self) -> None:
        """Закрывает HTTP-клиент Remnawave SDK"""
        client = getattr(self.sdk, "_client", None)
        if client is not None and not client.is_closed:
            await client.aclose()


    async def get_version(self) -> str | None:
        for attempt in range(5):
            try:
                return (await self.sdk.system.get_metadata()).version
            except UnauthorizedError:
                logger.error("Невалидный токен панели!")
                return None
            except httpx.HTTPError as e:
                if attempt < 4:
                    logger.warning(
                        f"Ошибка подключения к Remnawave ({type(e).__name__}: {e}), "
                        f"попытка {attempt + 1}/5..."
                    )
                    await asyncio.sleep(2)
                else:
                    logger.error(
                        f"Не удалось подключиться к Remnawave после 5 попыток: {type(e).__name__}: {e}"
                    )
        return None


    async def expire_day(self, notify_days: list[int] | None, end_notify: bool = False) -> dict[int, list[dict[str, str]]]:
        """Возвращает список из telegram id пользователей, чья подписка истекает через {days} дней"""
        start = 0
        days_list = list(notify_days or [])
        if end_notify and 0 not in days_list:
            days_list.append(0)
        days_list = sorted(days_list)

        if not days_list:
            return {}

        result: dict[int, list[dict[str, str]]] = {day: [] for day in days_list}
        notified_map = await database.notifications.get_all_days()
        updates: list[tuple[str, int]] = []
        now = datetime.now(timezone.utc)
        
        while True:
            response = await self.sdk.users.get_all_users(size=25, start=start)
            if not response.users:
                break
            
            for user in response.users:
                if not user.telegram_id:
                    continue

                sub_days = notified_map.get(user.username)
                final_day = None
                
                for day in days_list:
                    if now + timedelta(days=day) >= user.expire_at:
                        final_day = day
                        break
                
                if final_day is not None and (sub_days is None or final_day < sub_days):
                    result[final_day].append({"tg_id": user.telegram_id, "username": user.username})
                    notified_map[user.username] = final_day
                    updates.append((user.username, final_day))

            start += 25

        await database.notifications.bulk_create_or_update(updates)
        return result


    async def _get_hwid_limit(self):
        """Глобальный лимит устройств"""
        if self.hwid_limit is None:
            settings = (await self.sdk.subscriptions_settings.get_settings()).hwid_settings
            self.hwid_limit = settings.fallback_device_limit if settings.enabled else 0
        return self.hwid_limit


    async def _text_user_stats(self, user: UserResponseDto) -> UserStats:
        """Формирует и возвращает текст с информацией о подписке по его id и hwid"""
        global_hwid_limit = await self._get_hwid_limit()
        hwid = await self.sdk.hwid.get_hwid_user(user_id=str(user.id))
        
        if user.hwid_device_limit == 0:
            devices = INF
        elif user.hwid_device_limit is None:
            devices = global_hwid_limit
        else:
            devices = user.hwid_device_limit

        expire_time = INF if user.expire_at.year >= 2099 else user.expire_at.strftime('%d.%m.%Y')

        if user.status.lower() == 'expired':
            status = _emoji("5260342697075416641", "❌")
            text = (
                f"{status} {user.username}\n"
                "<blockquote expandable>"
                f"Подписка истекла {expire_time}"
                "</blockquote>\n\n"
            )
        else:
            status = _emoji("5260416304224936047", "✅")

            strategy = getattr(user.traffic_limit_strategy, "value", user.traffic_limit_strategy)
            traffic_period = TRAFFIC_STRATEGY_LABELS.get(strategy)
            traffic_limit = f"{_to_gb(user.traffic_limit_bytes)}ГБ" if user.traffic_limit_bytes else INF
            period_traffic_line = (
                f'{_emoji("5258330865674494479", "⚡️")} Трафик за {traffic_period}: '
                f'<b>{_to_gb(user.used_traffic_bytes)}ГБ из {traffic_limit}</b>\n'
                if traffic_period
                else ""
            )

            text = (
                f"{status} {user.username}\n"
                "<blockquote expandable>"
                f'{_emoji("5260730055880876557", "🔗")} Ссылка на подписку: '
                f'<code>{user.subscription_url}</code> <i>(нажмите, чтобы скопировать)</i>\n\n'

                f'{_emoji("5199457120428249992", "📆")} Дата истечения подписки: {expire_time}\n\n'

                f'{_emoji("5258508428212445001", "📱")} Количество устройств: <b>{int(hwid.total)}</b>/{devices}\n\n'

                f"{period_traffic_line}"
                f'{_emoji("5258391025281408576", "📈")} Трафик за всё время: '
                f'<b>{_to_gb(user.lifetime_used_traffic_bytes)}ГБ</b>'

                "</blockquote>\n\n"
            )

        return UserStats(
            username=user.username,
            rw_id=user.id,
            expire_time=expire_time,
            devices=devices,
            text=text,
            tg_id=int(user.telegram_id) if user.telegram_id is not None else None
        )


    async def user_stats(self, tg_id: str | int | None = None, username: str | None = None) -> list[UserStats]:
        """Функция получения статистики по tg_id или id.
        Возвращает список из инфы о всех подписках по тг айди или инфу о подписке по id"""
        users = []
        if username:
            try:
                users = [await self.sdk.users.get_user_by_username(username=username)]
            except NotFoundError:
                users = []

        if tg_id:
            responce = await self.sdk.users.get_users_stream(telegram_id=str(tg_id)) 
            users = responce.users

        if not users:
            return []

        return list(await asyncio.gather(*(self._text_user_stats(user) for user in users)))


    async def get_tg_id_by_rw_id(self, rw_id: int | str) -> int | None:
        """Возвращает telegram_id владельца подписки по её rw_id"""
        if not str(rw_id).isdigit():
            return None
        try:
            user = await self.sdk.users.get_user_by_id(user_id=int(rw_id))
        except NotFoundError:
            return None
        return int(user.telegram_id) if user.telegram_id is not None else None
        

    async def user_name(self, tg_id: str | int) -> list[str]:
        """Возвращает список значений username всех подписок по tg_id"""
        responce = await self.sdk.users.get_users_stream(telegram_id=str(tg_id))
        return [user.username for user in responce.users]


    async def delete_devices(self, rw_id: str) -> None:
        """Сбрасывает все устройства для подписки"""
        await self.sdk.hwid.delete_all_hwid_user(
            body=DeleteUserAllHwidDeviceRequestDto(
                user_id=rw_id
            )
        )


    async def create_user(self, 
        username: str, 
        tg_id: str, 
        month: int | None = 0, 
        days: int | None = 0, 
        traffic: int | None = None, 
        device_limit: int | None = None,
        squad_uuid: str | None = None
    ) -> str:
        """Создаёт подписку и возвращает её url"""
        end_date = datetime.now(timezone.utc) + timedelta(days=30*month) + timedelta(days=days)
        if username.isdigit():
            username = 'tg' + username
        res_user = username
        i = 1

        # проверяем существует ли уже пользователь с таким именем, если да - добавляем цифру в конце, пока не найдём свободное имя
        while True:
            try:
                await self.sdk.users.get_user_by_username(username=res_user)
                res_user = f"{username}{i}"
                i += 1
            except NotFoundError:
                break

        traffic = traffic * 1024 * 1024 * 1024 if traffic is not None else None
        target_squad = squad_uuid or config.subscription.base_squad_uuid

        new_user = await self.sdk.users.create_user(
            CreateUserBodyDto(
                username=res_user,
                telegram_id=str(tg_id),
                expire_at=end_date,
                active_internal_squads=[target_squad],
                traffic_limit_strategy="MONTH",
                traffic_limit_bytes=traffic,
                hwid_device_limit=device_limit
            )
        )
        return f'<code>{new_user.subscription_url}</code>'


    async def update_user(self, 
        username: str, 
        month: int | None = 0, 
        days: int | None = 0, 
        traffic: int | None = None, 
        device_limit: int | None = None,
        squad_uuid: str | None = None
    ) -> str:
        """Обновляет подписку по её {uuid} на {month} месяцев и возвращает её название"""
        user = await self.sdk.users.get_user_by_username(username=username)

        traffic = traffic * 1024 * 1024 * 1024 if traffic is not None else None

        # проверяем, истекла ли подписка
        if user.expire_at < datetime.now(timezone.utc):
            new_expire = datetime.now(timezone.utc) + timedelta(days=30*month) + timedelta(days=days)
        else:
            new_expire = user.expire_at + timedelta(days=30*month) + timedelta(days=days)

        await self.sdk.users.update_user(
            UpdateUserBodyDto(
                username=username,
                expire_at=new_expire,
                traffic_limit_strategy="MONTH",
                traffic_limit_bytes=traffic,
                hwid_device_limit=device_limit,
                active_internal_squads=[squad_uuid] if squad_uuid else None
            )
        )
        return user.username


    async def delete_user(self, username: str) -> int | None:
        """Удаление сабки пользователя"""
        user = await self.sdk.users.get_user_by_username(username=username)
        await self.sdk.users.delete_user(user.id)
        return user.telegram_id


    async def disable_user(self, username: str) -> tuple[int | None, str]:
        """Отключение сабки пользователя"""
        user = await self.sdk.users.get_user_by_username(username=username)
        disabled = await self.sdk.users.disable_user(user.id)
        return disabled.telegram_id, disabled.username

remna = Remnawave(
    token=config.remnawave.token,
    panel_url=config.remnawave.panel_url
)
