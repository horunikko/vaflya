import re
from datetime import datetime, timedelta, timezone
from typing import Literal

import aiosqlite
from pydantic import BaseModel

MSK_TZ = timezone(timedelta(hours=3))
VALID_PROMO_TYPES = ("discount_percent", "bonus_days", "gift_days")
CODE_RE = re.compile(r"^[A-Za-z0-9_-]{2,32}$")

PromoType = Literal["discount_percent", "bonus_days", "gift_days"]


def _parse_utc(iso_str: str) -> datetime:
    dt = datetime.fromisoformat(iso_str)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class PromoModel(BaseModel):
    id: int
    code: str
    promo_type: PromoType
    value: int
    max_uses: int | None
    used_count: int
    expires_at: str | None
    is_active: bool
    created_at: str

    def is_expired(self, now_utc: datetime | None = None) -> bool:
        if not self.expires_at:
            return False
        now = now_utc or datetime.now(timezone.utc)
        return _parse_utc(self.expires_at) <= now

    def is_exhausted(self) -> bool:
        return self.max_uses is not None and self.used_count >= self.max_uses

    def is_usable(self, now_utc: datetime | None = None) -> bool:
        return self.is_active and not self.is_expired(now_utc) and not self.is_exhausted()


class PromoUsageModel(BaseModel):
    telegram_id: int
    username: str | None
    payment_id: str | None
    used_at: str


class PromoStatsModel(BaseModel):
    promo: PromoModel
    attached_count: int
    recent_usages: list[PromoUsageModel]


def _row_to_promo(row: aiosqlite.Row) -> PromoModel:
    return PromoModel(
        id=row["id"],
        code=row["code"],
        promo_type=row["promo_type"],
        value=row["value"],
        max_uses=row["max_uses"],
        used_count=row["used_count"],
        expires_at=row["expires_at"],
        is_active=bool(row["is_active"]),
        created_at=row["created_at"],
    )


class Promocodes:
    def __init__(self, database):
        self.database = database

    async def create(
        self,
        code: str,
        promo_type: str,
        value: int,
        max_uses: int | None = None,
        expires_at: str | None = None,
    ) -> PromoModel:
        norm_code = code.strip().upper()
        if not CODE_RE.match(norm_code):
            raise ValueError("Код должен содержать 2–32 символа (латиница, цифры, _ или -)")
        if promo_type not in VALID_PROMO_TYPES:
            raise ValueError(f"Некорректный тип промокода: {promo_type}")
        if promo_type == "discount_percent":
            if not (1 <= value <= 99):
                raise ValueError("Скидка должна быть в диапазоне от 1 до 99%")
        else:
            if not (1 <= value <= 3650):
                raise ValueError("Количество дней должно быть от 1 до 3650")
        if max_uses is not None and max_uses < 1:
            raise ValueError("Лимит использований должен быть ≥ 1")

        created_at = datetime.now(timezone.utc).isoformat()
        async with self.database.connect() as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """
                INSERT INTO promocodes (code, promo_type, value, max_uses, used_count, expires_at, is_active, created_at)
                VALUES (?, ?, ?, ?, 0, ?, 1, ?)
                """,
                (norm_code, promo_type, value, max_uses, expires_at, created_at),
            )
            promo_id = cursor.lastrowid
            await db.commit()

            async with db.execute("SELECT * FROM promocodes WHERE id = ?", (promo_id,)) as c:
                row = await c.fetchone()
            return _row_to_promo(row)

    async def get_by_id(self, promo_id: int) -> PromoModel | None:
        async with self.database.connect() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM promocodes WHERE id = ?", (promo_id,)) as cursor:
                row = await cursor.fetchone()
            return _row_to_promo(row) if row else None

    async def get_by_code(self, code: str) -> PromoModel | None:
        norm_code = code.strip().upper()
        if not norm_code:
            return None
        async with self.database.connect() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM promocodes WHERE code = ? COLLATE NOCASE", (norm_code,)) as cursor:
                row = await cursor.fetchone()
            return _row_to_promo(row) if row else None

    async def list_paginated(self, limit: int = 6, offset: int = 0) -> tuple[list[PromoModel], int]:
        async with self.database.connect() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT COUNT(*) FROM promocodes") as cursor:
                total = (await cursor.fetchone())[0]
            async with db.execute(
                "SELECT * FROM promocodes ORDER BY id DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ) as cursor:
                rows = await cursor.fetchall()
            return [_row_to_promo(r) for r in rows], total

    async def get_summary(self) -> dict[str, int]:
        now = datetime.now(timezone.utc)
        async with self.database.connect() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM promocodes") as cursor:
                rows = await cursor.fetchall()
        promos = [_row_to_promo(r) for r in rows]
        return {
            "total": len(promos),
            "active": sum(1 for p in promos if p.is_usable(now)),
            "total_usages": sum(p.used_count for p in promos),
        }

    async def set_active(self, promo_id: int, is_active: bool) -> None:
        async with self.database.connect() as db:
            await db.execute(
                "UPDATE promocodes SET is_active = ? WHERE id = ?",
                (1 if is_active else 0, promo_id),
            )
            await db.commit()

    async def delete(self, promo_id: int) -> None:
        async with self.database.connect() as db:
            await db.execute("DELETE FROM promocodes WHERE id = ?", (promo_id,))
            await db.commit()

    async def get_stats(self, promo_id: int, recent_limit: int = 5) -> PromoStatsModel | None:
        async with self.database.connect() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM promocodes WHERE id = ?", (promo_id,)) as cursor:
                promo_row = await cursor.fetchone()
            if not promo_row:
                return None
            promo = _row_to_promo(promo_row)

            async with db.execute(
                "SELECT COUNT(*) FROM user_active_promos WHERE promo_id = ?",
                (promo_id,),
            ) as cursor:
                attached_count = (await cursor.fetchone())[0]

            async with db.execute(
                """
                SELECT pu.telegram_id, u.username, pu.payment_id, pu.used_at
                FROM promo_usages pu
                LEFT JOIN users u ON u.telegram_id = pu.telegram_id
                WHERE pu.promo_id = ?
                ORDER BY pu.id DESC
                LIMIT ?
                """,
                (promo_id, recent_limit),
            ) as cursor:
                usage_rows = await cursor.fetchall()

            recent_usages = [
                PromoUsageModel(
                    telegram_id=r["telegram_id"],
                    username=r["username"],
                    payment_id=r["payment_id"],
                    used_at=r["used_at"],
                )
                for r in usage_rows
            ]
            return PromoStatsModel(
                promo=promo,
                attached_count=attached_count,
                recent_usages=recent_usages,
            )

    async def has_used(self, promo_id: int, telegram_id: int) -> bool:
        async with self.database.connect() as db:
            async with db.execute(
                "SELECT 1 FROM promo_usages WHERE promo_id = ? AND telegram_id = ?",
                (promo_id, telegram_id),
            ) as cursor:
                return (await cursor.fetchone()) is not None

    async def validate_for_user(self, code: str, telegram_id: int) -> tuple[PromoModel | None, str | None]:
        promo = await self.get_by_code(code)
        if not promo:
            return None, "Промокод не найден"
        if not promo.is_active:
            return None, "Промокод отключён"
        if promo.is_expired():
            return None, "Срок действия промокода истёк"
        if await self.has_used(promo.id, telegram_id):
            return None, "Вы уже использовали этот промокод"
        if promo.is_exhausted():
            return None, "Лимит активаций промокода исчерпан"
        return promo, None

    async def attach_to_user(self, telegram_id: int, promo_id: int) -> None:
        attached_at = datetime.now(timezone.utc).isoformat()
        async with self.database.connect() as db:
            await db.execute(
                """
                INSERT INTO user_active_promos (telegram_id, promo_id, attached_at)
                VALUES (?, ?, ?)
                ON CONFLICT(telegram_id) DO UPDATE SET
                    promo_id = excluded.promo_id,
                    attached_at = excluded.attached_at
                """,
                (telegram_id, promo_id, attached_at),
            )
            await db.commit()

    async def detach_from_user(self, telegram_id: int) -> None:
        async with self.database.connect() as db:
            await db.execute(
                "DELETE FROM user_active_promos WHERE telegram_id = ?",
                (telegram_id,),
            )
            await db.commit()

    async def get_user_active_promo(self, telegram_id: int) -> PromoModel | None:
        async with self.database.connect() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """
                SELECT p.*
                FROM user_active_promos uap
                JOIN promocodes p ON p.id = uap.promo_id
                WHERE uap.telegram_id = ?
                """,
                (telegram_id,),
            ) as cursor:
                row = await cursor.fetchone()
            return _row_to_promo(row) if row else None

    async def reserve_gift_usage(self, promo_id: int, telegram_id: int) -> tuple[bool, str | None]:
        now = datetime.now(timezone.utc)
        async with self.database.connect() as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute("SELECT * FROM promocodes WHERE id = ?", (promo_id,)) as cursor:
                row = await cursor.fetchone()
            if not row:
                await db.rollback()
                return False, "Промокод не найден"

            promo = _row_to_promo(row)
            if not promo.is_active:
                await db.rollback()
                return False, "Промокод отключён"
            if promo.is_expired(now):
                await db.rollback()
                return False, "Срок действия промокода истёк"

            async with db.execute(
                "SELECT 1 FROM promo_usages WHERE promo_id = ? AND telegram_id = ?",
                (promo_id, telegram_id),
            ) as cursor:
                if await cursor.fetchone():
                    await db.rollback()
                    return False, "Вы уже использовали этот промокод"

            if promo.is_exhausted():
                await db.rollback()
                return False, "Лимит активаций промокода исчерпан"

            await db.execute(
                """
                INSERT INTO promo_usages (promo_id, telegram_id, payment_id, used_at)
                VALUES (?, ?, NULL, ?)
                """,
                (promo_id, telegram_id, now.isoformat()),
            )
            await db.execute(
                "UPDATE promocodes SET used_count = used_count + 1 WHERE id = ?",
                (promo_id,),
            )
            await db.commit()
            return True, None

    async def rollback_gift_usage(self, promo_id: int, telegram_id: int) -> None:
        async with self.database.connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            cursor = await db.execute(
                """
                DELETE FROM promo_usages
                WHERE promo_id = ? AND telegram_id = ? AND payment_id IS NULL
                """,
                (promo_id, telegram_id),
            )
            if cursor.rowcount == 1:
                await db.execute(
                    "UPDATE promocodes SET used_count = MAX(0, used_count - 1) WHERE id = ?",
                    (promo_id,),
                )
            await db.commit()

    async def record_payment_usage(self, promo_id: int, telegram_id: int, payment_id: str) -> bool:
        now_iso = datetime.now(timezone.utc).isoformat()
        async with self.database.connect() as db:
            await db.execute("BEGIN IMMEDIATE")
            cursor = await db.execute(
                """
                INSERT OR IGNORE INTO promo_usages (promo_id, telegram_id, payment_id, used_at)
                VALUES (?, ?, ?, ?)
                """,
                (promo_id, telegram_id, payment_id, now_iso),
            )
            inserted = cursor.rowcount == 1
            if inserted:
                await db.execute(
                    "UPDATE promocodes SET used_count = used_count + 1 WHERE id = ?",
                    (promo_id,),
                )
            await db.execute(
                "DELETE FROM user_active_promos WHERE telegram_id = ? AND promo_id = ?",
                (telegram_id, promo_id),
            )
            await db.commit()
            return inserted
