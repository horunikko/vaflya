import asyncio
import contextlib
import logging

from rich import box
from rich.table import Table
from rich.console import Console

from packaging.version import Version

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramUnauthorizedError

import aiohttp
from aiohttp import web


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)

logging.getLogger("aiogram").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

with open("version.txt", "r", encoding="utf-8") as f:
    CURRENT_VERSION = f.read().strip()
UPDATE_URL_CHECK = "https://raw.githubusercontent.com/horunikko/Vaflya/main/version.txt"


from handlers.menu import push
from database import database
from payment.webhook import yookassa_webhook
from payment.yookassa import close_session as close_yookassa_session
from config import config
from service.remna import remna


bot = Bot(token=config.telegram.token)
dp = Dispatcher()


from handlers import router as handler_router
from admin import router as admin_router
dp.include_router(handler_router)
dp.include_router(admin_router)


async def start_webhook(bot) -> web.AppRunner:
    app = web.Application()
    app["bot"] = bot

    app.router.add_get("/health", lambda _: web.Response(text="ok"))
    app.router.add_post("/yookassa/webhook", yookassa_webhook)
    runner = web.AppRunner(app)

    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 8080)
    await site.start()
    return runner


async def check_updates() -> str | None:
    try:
        timeout = aiohttp.ClientTimeout(total=5)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(UPDATE_URL_CHECK) as response:
                response.raise_for_status()
                latest_version = (await response.text()).strip()

        if Version(latest_version.lstrip("v")) > Version(CURRENT_VERSION.lstrip("v")):
            return latest_version

        return None

    except (aiohttp.ClientError, TimeoutError, KeyError, ValueError):
        return None


def start_message(
        bot_name: str,
        panel_version: str,
        bot_version: str
    ):

    console = Console(color_system="truecolor")

    table = Table(
        #show_header=False,
        box=box.ROUNDED,
        border_style="#d49bba",
        width=50,
        padding=0
    )

    table.add_column(f"Vaflya {CURRENT_VERSION}", style="white", justify="center")

    if bot_version:
        table.add_row(f"Доступно обновление: {CURRENT_VERSION} → {bot_version}")
        table.add_section()

    table.add_row("Автор → https://t.me/ahorotoru", style="white")
    table.add_section()

    table.add_row(f"[{'#b5eed7'}] {bot_name} [/{"#b5eed7"}]")
    table.add_row(f"Remnawave: [{'#b5eed7'}]{panel_version}[/{"#b5eed7"}]")

    console.print(table)


async def main():
    push_task: asyncio.Task | None = None
    runner: web.AppRunner | None = None

    try:
        try:
            dp["bot_info"] = await bot.get_me()
        except TelegramUnauthorizedError:
            logger.error("Невалидный конфиг телеграм-бота!")
            return

        panel_version = await remna.get_version()
        if panel_version is None:
            return
        
        await database.init_db()

        push_task = asyncio.create_task(push(bot))
        runner = await start_webhook(bot)

        bot_last_version = await check_updates()

        start_message(
            bot_name=dp["bot_info"].first_name,
            panel_version=panel_version,
            bot_version=bot_last_version
        )

        await dp.start_polling(bot)
    finally:
        if push_task is not None:
            push_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await push_task

        if runner is not None:
            await runner.cleanup()

        await close_yookassa_session()
        await remna.close()
        await bot.session.close()


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Выключение бота...")