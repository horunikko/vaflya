from contextlib import asynccontextmanager
from typing import AsyncGenerator

import aiosqlite
from .payment import Payment
from .users import Users
from .notifications import Notification
from .promocodes import Promocodes


class Database:
    """Класс конфига базы данных"""
    def __init__(self, path: str):
        self.path = path

        self.payment = Payment(self)
        self.users = Users(self)
        self.notifications = Notification(self)
        self.promocodes = Promocodes(self)


    @asynccontextmanager
    async def connect(self) -> AsyncGenerator[aiosqlite.Connection, None]:
        async with aiosqlite.connect(self.path, timeout=5.0) as db:
            await db.execute("PRAGMA busy_timeout = 5000;")
            await db.execute("PRAGMA foreign_keys = ON;")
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
            await db.execute("""
            CREATE TABLE IF NOT EXISTS promocodes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL UNIQUE COLLATE NOCASE,
                promo_type TEXT NOT NULL CHECK(promo_type IN ('discount_percent', 'bonus_days', 'gift_days')),
                value INTEGER NOT NULL,
                max_uses INTEGER,
                used_count INTEGER NOT NULL DEFAULT 0,
                expires_at TEXT,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            )
            """)
            await db.execute("""
            CREATE TABLE IF NOT EXISTS promo_usages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                promo_id INTEGER NOT NULL,
                telegram_id INTEGER NOT NULL,
                payment_id TEXT,
                used_at TEXT NOT NULL,
                FOREIGN KEY (promo_id) REFERENCES promocodes(id) ON DELETE CASCADE,
                UNIQUE(promo_id, telegram_id)
            )
            """)
            await db.execute("""
            CREATE TABLE IF NOT EXISTS user_active_promos (
                telegram_id INTEGER PRIMARY KEY,
                promo_id INTEGER NOT NULL,
                attached_at TEXT NOT NULL,
                FOREIGN KEY (promo_id) REFERENCES promocodes(id) ON DELETE CASCADE
            )
            """)
            await db.execute("CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);")
            await db.execute("CREATE INDEX IF NOT EXISTS idx_promo_usages_promo_id ON promo_usages(promo_id);")
            await db.execute("CREATE INDEX IF NOT EXISTS idx_user_active_promos_promo_id ON user_active_promos(promo_id);")
            await db.commit()


database = Database("app/database/database.db")