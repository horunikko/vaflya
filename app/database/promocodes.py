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
        now_iso = datetime.now(timezone.utc).isoformat()
        async with self.database.connect() as db:
            async with db.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    COALESCE(SUM(CASE
                        WHEN is_active = 1
                         AND (max_uses IS NULL OR used_count < max_uses)
                         AND (expires_at IS NULL OR julianday(expires_at) > julianday(?))
                        THEN 1 ELSE 0
                    END), 0) AS active,
                    COALESCE(SUM(used_count), 0) AS total_usages
                FROM promocodes
                """,
                (now_iso,),
            ) as cursor:
                row = await cursor.fetchone()
        return {
            "total": row[0],
            "active": row[1],
            "total_usages": row[2],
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

    async def has_used(self, promo_id: int, telegram_id: int) -> bool:
        async with self.database.connect() as db:
            async with db.execute(
                "SELECT 1 FROM promo_usages WHERE promo_id = ? AND telegram_id = ?",
                (promo_id, telegram_id),
            ) as cursor:
                return (await cursor.fetchone()) is not None

    async def validate_for_user(self, code: str, telegram_id: int) -> tuple[PromoModel | None, str | None]:
        norm_code = code.strip().upper()
        if not norm_code:
            return None, "Промокод не найден"
        async with self.database.connect() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """
                SELECT
                    p.*,
                    EXISTS(
                        SELECT 1 FROM promo_usages pu
                        WHERE pu.promo_id = p.id AND pu.telegram_id = ?
                    ) AS already_used
                FROM promocodes p
                WHERE p.code = ? COLLATE NOCASE
                """,
                (telegram_id, norm_code),
            ) as cursor:
                row = await cursor.fetchone()
        if not row:
            return None, "Промокод не найден"
        promo = _row_to_promo(row)
        if not promo.is_active:
            return None, "Промокод отключён"
        if promo.is_expired():
            return None, "Срок действия промокода истёк"
        if bool(row["already_used"]):
            return None, "Вы уже использовали этот промокод"
        if promo.is_exhausted():
            return None, "Лимит активаций промокода исчерпан"
        return promo, None

    async def check_and_detach_active_promo(
        self, telegram_id: int
    ) -> tuple[PromoModel | None, str | None, str | None]:
        """Проверяет прикреплённый промокод пользователя за одно соединение.
        Возвращает (valid_promo, error_reason, detached_code).
        Если промокод невалиден — открепляет его сразу."""
        async with self.database.connect() as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                """
                SELECT
                    p.*,
                    EXISTS(
                        SELECT 1 FROM promo_usages pu
                        WHERE pu.promo_id = p.id AND pu.telegram_id = uap.telegram_id
                    ) AS already_used
                FROM user_active_promos uap
                JOIN promocodes p ON p.id = uap.promo_id
                WHERE uap.telegram_id = ?
                """,
                (telegram_id,),
            ) as cursor:
                row = await cursor.fetchone()
            if not row:
                return None, None, None

            promo = _row_to_promo(row)
            err: str | None = None
            if not promo.is_active:
                err = "Промокод отключён"
            elif promo.is_expired():
                err = "Срок действия промокода истёк"
            elif bool(row["already_used"]):
                err = "Вы уже использовали этот промокод"
            elif promo.is_exhausted():
                err = "Лимит активаций промокода исчерпан"

            if err is not None:
                await db.execute(
                    "DELETE FROM user_active_promos WHERE telegram_id = ?",
                    (telegram_id,),
                )
                await db.commit()
                return None, err, promo.code

            return promo, None, None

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
