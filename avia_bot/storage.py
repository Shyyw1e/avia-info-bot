"""SQLite: только Telegram user_id и четыре пользовательских настройки."""
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
import sqlite3

from .domain import Preferences, StorageError, UserInputError


class SettingsStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._connect() as connection:
                connection.execute('''CREATE TABLE IF NOT EXISTS preferences (
                    user_id INTEGER PRIMARY KEY,
                    airport TEXT NOT NULL, event TEXT NOT NULL,
                    date_spec TEXT NOT NULL, page_size INTEGER NOT NULL
                )''')
        except (OSError, sqlite3.Error) as exc:
            raise StorageError('Не удалось создать базу настроек.') from exc

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=3)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def get(self, user_id: int) -> Preferences:
        try:
            with self._connect() as connection:
                row = connection.execute('SELECT airport, event, date_spec, page_size '
                                         'FROM preferences WHERE user_id = ?', (user_id,)).fetchone()
            return Preferences(**dict(row)) if row else Preferences()
        except (sqlite3.Error, UserInputError) as exc:
            raise StorageError('Не удалось прочитать настройки. Попробуйте /forget для сброса.') from exc

    def save(self, user_id: int, preferences: Preferences):
        values = asdict(preferences)
        try:
            with self._connect() as connection:
                connection.execute('''INSERT INTO preferences
                    (user_id, airport, event, date_spec, page_size) VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET airport=excluded.airport,
                    event=excluded.event, date_spec=excluded.date_spec, page_size=excluded.page_size''',
                    (user_id, values['airport'], values['event'], values['date_spec'], values['page_size']))
        except sqlite3.Error as exc:
            raise StorageError('Не удалось сохранить настройки. Повторите позже.') from exc

    def forget(self, user_id: int):
        try:
            with self._connect() as connection:
                connection.execute('DELETE FROM preferences WHERE user_id = ?', (user_id,))
        except sqlite3.Error as exc:
            raise StorageError('Не удалось удалить настройки.') from exc
