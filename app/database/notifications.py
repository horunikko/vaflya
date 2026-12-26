class Notification():
    def __init__(self, database):
        self.database = database

    
    async def create_or_update(self, username: str, notify_days: int | None = None) -> None:
        """Функция создания/обновления уведомлений об окончании подписки"""
        async with self.database.connect() as db:

            await db.execute("""
                INSERT INTO notifications (
                    username,
                    notify_days
                )
                VALUES (?, ?)
                             
                ON CONFLICT(username) DO UPDATE SET
                    notify_days=excluded.notify_days
                """, (username, notify_days))
            
            await db.commit()

    
    async def get_days(self, username: str) -> int | None:
        """Функция получения количества уведомлений у пользователя"""
        async with self.database.connect() as db:

            async with db.execute(""" 
                SELECT notify_days
                FROM notifications WHERE 
                username = ? 
            """, (username,)) as cursor:
                
                row = await cursor.fetchone()
                return row[0] if row else None


    async def get_all_days(self) -> dict[str, int | None]:
        """Возвращает словарь {username: notify_days} для всех записей"""
        async with self.database.connect() as db:
            async with db.execute(
                "SELECT username, notify_days FROM notifications"
            ) as cursor:
                rows = await cursor.fetchall()
                return {row[0]: row[1] for row in rows}


    async def bulk_create_or_update(self, items: list[tuple[str, int | None]]) -> None:
        """Пакетно создаёт/обновляет записи уведомлений за одну транзакцию"""
        if not items:
            return
        async with self.database.connect() as db:
            await db.executemany("""
                INSERT INTO notifications (
                    username,
                    notify_days
                )
                VALUES (?, ?)

                ON CONFLICT(username) DO UPDATE SET
                    notify_days=excluded.notify_days
            """, items)
            await db.commit()