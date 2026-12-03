"""Запуск Telegram long polling: python -m avia_bot."""
import logging
import sys

from telegram.error import Conflict, InvalidToken, NetworkError, TelegramError, TimedOut

from .bot import build_application
from .config import Config, ConfigError
from .domain import StorageError


class SafeNetworkLog(logging.Filter):
    """Сохраняет сообщение о повторе без трассировки с HTTP-адресом/токеном."""
    def filter(self, record):
        if record.levelno >= logging.WARNING:
            record.msg = 'Telegram: временная ошибка сети; выполняется подключение или повторная попытка.'
            record.args = ()
            record.exc_info = None
            record.exc_text = None
        return True


def main():
    logging.basicConfig(level=logging.WARNING, format='%(levelname)s: %(message)s')
    logging.getLogger('httpx').setLevel(logging.WARNING)
    network_logger = logging.getLogger('telegram.ext._utils.networkloop')
    if not any(isinstance(item, SafeNetworkLog) for item in network_logger.filters):
        network_logger.addFilter(SafeNetworkLog())
    try:
        config = Config.load()
        print('Конфигурация загружена.', flush=True)
        application = build_application(config)
        print('Подключение к Telegram: проверка токена бота…', flush=True)
        application.run_polling(allowed_updates=['message', 'callback_query'],
                                drop_pending_updates=False, bootstrap_retries=3, timeout=20)
    except (ConfigError, StorageError) as exc:
        print(f'Ошибка запуска: {exc}', file=sys.stderr)
        return 1
    except InvalidToken:
        print('Telegram отклонил токен. Проверьте TELEGRAM_BOT_TOKEN в .env.', file=sys.stderr)
        return 1
    except Conflict:
        print('Конфликт Telegram: остановите другую копию бота с тем же токеном.', file=sys.stderr)
        return 1
    except TimedOut:
        print('Истекло время подключения к Telegram. Проверьте доступ к api.telegram.org '
              'из терминала; при необходимости включите VPN для всего сетевого трафика. '
              'Ключ Яндекс Расписаний к этой ошибке не относится.', file=sys.stderr)
        return 1
    except NetworkError:
        print('Сетевая ошибка Telegram. Проверьте интернет, DNS и доступ к api.telegram.org.', file=sys.stderr)
        return 1
    except TelegramError:
        print('Telegram не смог выполнить запрос. Повторите запуск позже.', file=sys.stderr)
        return 1
    print('Цикл бота завершён.', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
