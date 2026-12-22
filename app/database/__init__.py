from contextlib import asynccontextmanager
from typing import AsyncGenerator

import aiosqlite
from .payment import Payment
from .users import Users
from .notifications import Notification


class Database:
    """Класс конфига базы данных"""
    def __init__(self, path: str):
        self.path = path

        self.payment = Payment(self)
        self.users = Users(self)
        self.notifications = Notification(self)


    @asynccontextmanager
    async def connect(self) -> AsyncGenerator[aiosqlite.Connection, None]:
        async with aiosqlite.connect(self.path, timeout=5.0) as db:
            await db.execute("PRAGMA busy_timeout = 5000;")
            yield db


    async def init_db(self) -> None:
        """Инициализация бд"""
        async with self.connect() as db:
            await db.execute("PRAGMA journal_mode=WAL;")

            await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                telegram_id INTEGER PRIMARY KEY,
                username TEXT,
                referral_from INTEGER,
                referral_code TEXT UNIQUE,
                referral_count INTEGER DEFAULT 0,
                has_payed_sub INTEGER
            )
            """)

            await db.execute("""
            CREATE TABLE IF NOT EXISTS payments (
                payment_id TEXT PRIMARY KEY,
                processed INTEGER DEFAULT 0
            )
            """)

            await db.execute("""
            CREATE TABLE IF NOT EXISTS notifications (
                username TEXT PRIMARY KEY,
                notify_days INTEGER
            )
            """)
            await db.execute("CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);")
            await db.commit()


database = Database("app/database/database.db")