"""Конфигурация берётся из окружения и локального .env, секреты не выводятся."""
from dataclasses import dataclass
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    telegram_token: str
    provider: str
    yandex_key: str
    database: Path

    @classmethod
    def load(cls):
        load_dotenv(ROOT / '.env', override=False)
        token = os.getenv('TELEGRAM_BOT_TOKEN', '').strip()
        provider = os.getenv('FLIGHT_PROVIDER', 'yandex').strip().lower()
        key = os.getenv('YANDEX_RASP_API_KEY', '').strip()
        if not token or token == 'paste_token_here':
            raise ConfigError('Укажите TELEGRAM_BOT_TOKEN в .env (токен от @BotFather).')
        if provider not in ('yandex', 'demo'):
            raise ConfigError('FLIGHT_PROVIDER должен быть yandex или demo.')
        if provider == 'yandex' and not key:
            raise ConfigError('Укажите YANDEX_RASP_API_KEY либо явно включите FLIGHT_PROVIDER=demo.')
        database = Path(os.getenv('BOT_DATABASE', 'data/settings.sqlite3'))
        if not database.is_absolute():
            database = ROOT / database
        return cls(token, provider, key, database)
