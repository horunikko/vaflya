import aiosqlite


class Payment:
    def __init__(self, database):
        self.database = database


    async def record_create(self, payment_id: str) -> None:
        """Создаёт запись в бд при создании платежа пользователем"""
        async with aiosqlite.connect(self.database.path) as db:

            await db.execute("""
                INSERT OR IGNORE INTO payments (payment_id)
                VALUES (?)
            """, (payment_id,))

            await db.commit()


    async def is_processed(self, payment_id: str) -> bool:
        """Возвращает True если платёж уже прошёл.
        Нужно для предотвращения повторной выдачи/продления подписки"""
        async with aiosqlite.connect(self.database.path) as db:

            async with db.execute("""
                SELECT processed
                FROM payments
                WHERE payment_id = ?
            """, (payment_id,)) as cursor:
                row = await cursor.fetchone()
            
            return bool(row and row[0] == 1)


    async def try_start_processing(self, payment_id: str) -> bool:
        """Атомарно переводит платёж из статуса pending (0) в processing (2).
        Возвращает True, если захват успешен, иначе False (уже обрабатывается или обработан)."""
        async with aiosqlite.connect(self.database.path) as db:
            await db.execute("BEGIN IMMEDIATE")
            await db.execute("""
                INSERT OR IGNORE INTO payments (payment_id, processed)
                VALUES (?, 0)
            """, (payment_id,))

            cursor = await db.execute("""
                UPDATE payments
                SET processed = 2
                WHERE payment_id = ? AND processed = 0
            """, (payment_id,))
            acquired = cursor.rowcount == 1
            await db.commit()
            return acquired


    async def reset_processing(self, payment_id: str) -> None:
        """Возвращает платёж из статуса processing (2) в pending (0) при ошибке обработки"""
        async with aiosqlite.connect(self.database.path) as db:
            await db.execute("""
                UPDATE payments
                SET processed = 0
                WHERE payment_id = ? AND processed = 2
            """, (payment_id,))
            await db.commit()


    async def mark_processed(self, payment_id: str) -> None:
        """Помечает платёж выполненным"""
        async with aiosqlite.connect(self.database.path) as db:

            await db.execute("""
                UPDATE payments
                SET processed = 1
                WHERE payment_id = ?
            """, (payment_id,))

            await db.commit()