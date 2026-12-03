"""Документированный API Яндекс Расписаний и отдельный учебный провайдер."""
from abc import ABC, abstractmethod
import asyncio
from collections import OrderedDict
from datetime import date, datetime
import json
from pathlib import Path
import time

import httpx

from .domain import AIRPORTS, EVENTS, Flight, MSK, ProviderError, Schedule

API_BASE = 'https://api.rasp.yandex-net.ru/v3.0/'


class ScheduleProvider(ABC):
    @abstractmethod
    async def get_schedule(self, airport: str, event: str, day: date) -> Schedule:
        pass

    async def close(self):
        pass


def parse_flight(row: dict, event: str) -> Flight:
    if not isinstance(row, dict) or not isinstance(row.get('thread'), dict):
        raise ValueError('Неверная запись рейса')
    thread = row['thread']
    number = thread['number']
    route = thread['title']
    timestamp = row[event]
    if not all(isinstance(value, str) and value.strip() for value in (number, route, timestamp)):
        raise ValueError('Отсутствуют обязательные поля рейса')
    scheduled = datetime.fromisoformat(timestamp)
    if scheduled.tzinfo is None:
        scheduled = scheduled.replace(tzinfo=MSK)
    carrier = thread.get('carrier') or {}
    if not isinstance(carrier, dict):
        raise ValueError('Неверный перевозчик')
    return Flight(number[:40], route[:250], str(carrier.get('title') or 'Не указан')[:120],
                  scheduled.astimezone(MSK), str(row.get('terminal') or 'Не указан')[:40])


class YandexProvider(ScheduleProvider):
    def __init__(self, key: str, client: httpx.AsyncClient | None = None):
        self.client = client or httpx.AsyncClient(base_url=API_BASE,
            headers={'Authorization': key}, timeout=httpx.Timeout(15, connect=5),
            limits=httpx.Limits(max_connections=5))

    async def close(self):
        await self.client.aclose()

    async def get_schedule(self, airport: str, event: str, day: date) -> Schedule:
        if airport not in AIRPORTS or event not in EVENTS:
            raise ProviderError('Неизвестный аэропорт или тип расписания.')
        offset = 0
        rows = []
        previous_page = None
        try:
            while True:
                response = await self.client.get('schedule/', params={
                    'station': airport, 'system': 'iata', 'transport_types': 'plane',
                    'event': event, 'date': day.isoformat(), 'result_timezone': 'Europe/Moscow',
                    'lang': 'ru_RU', 'format': 'json', 'limit': 100, 'offset': offset,
                })
                if response.status_code in (401, 403):
                    raise ProviderError('API отклонил ключ доступа. Обратитесь к владельцу бота.')
                if response.status_code == 429:
                    raise ProviderError('Достигнут лимит запросов к расписанию. Повторите позже.')
                response.raise_for_status()
                if len(response.content) > 8 * 1024 * 1024:
                    raise ProviderError('API вернул слишком большой ответ.')
                payload = response.json()
                if not isinstance(payload, dict) or not isinstance(payload.get('schedule'), list):
                    raise ValueError('Нет списка schedule')
                page = payload['schedule']
                pagination = payload['pagination']
                if not isinstance(pagination, dict):
                    raise ValueError('Неверная пагинация')
                total = pagination['total']
                if type(total) is not int or total < 0 or total > 5000:
                    raise ValueError('Неверное количество рейсов')
                if pagination.get('offset', offset) != offset or offset + len(page) > total:
                    raise ValueError('Несогласованная пагинация')
                if previous_page is not None and page == previous_page:
                    raise ValueError('API повторил предыдущую страницу')
                previous_page = page
                rows.extend(page)
                offset += len(page)
                if offset >= total:
                    break
                if not page or offset > 5000:
                    raise ValueError('Пагинация не продвигается')
            flights = tuple(sorted((parse_flight(row, event) for row in rows), key=lambda f: f.scheduled))
            return Schedule(airport, event, day, flights, datetime.now(MSK), 'Яндекс Расписания')
        except ProviderError:
            raise
        except httpx.TimeoutException as exc:
            raise ProviderError('Сервис расписания не ответил вовремя. Повторите позже.') from exc
        except httpx.HTTPError as exc:
            raise ProviderError('Сервис расписания временно недоступен. Повторите позже.') from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise ProviderError('Не удалось разобрать ответ API. Сообщите владельцу бота.') from exc


class DemoProvider(ScheduleProvider):
    """Явные вымышленные рейсы, а не сохранённое актуальное табло."""
    async def get_schedule(self, airport: str, event: str, day: date) -> Schedule:
        if airport not in AIRPORTS or event not in EVENTS:
            raise ProviderError('Неизвестный аэропорт или тип расписания.')
        path = Path(__file__).resolve().parents[1] / 'data/fixtures/demo_schedule.json'
        try:
            records = json.loads(path.read_text(encoding='utf-8'))[airport]
            rows = []
            for row in records:
                route = f'Москва — {row["city"]}' if event == 'departure' else f'{row["city"]} — Москва'
                rows.append(Flight(row['number'], route, row['carrier'],
                    datetime.fromisoformat(f'{day.isoformat()}T{row["time"]}:00+03:00'), row['terminal']))
            return Schedule(airport, event, day, tuple(rows), datetime.now(MSK),
                            'Учебные вымышленные данные', demo=True)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ProviderError('Не удалось загрузить учебный пример.') from exc


class CachedProvider(ScheduleProvider):
    """Общий ограниченный TTL-кеш; ошибки не кешируются и не подменяют данные."""
    def __init__(self, provider: ScheduleProvider, ttl: float = 60, max_entries: int = 32):
        self.provider = provider
        self.ttl = ttl
        self.max_entries = max_entries
        self._cache = OrderedDict()
        self._lock = asyncio.Lock()

    async def close(self):
        await self.provider.close()

    async def get_schedule(self, airport: str, event: str, day: date) -> Schedule:
        key = (airport, event, day)
        async with self._lock:
            cached = self._cache.get(key)
            if cached and time.monotonic() - cached[0] < self.ttl:
                self._cache.move_to_end(key)
                return cached[1]
            result = await self.provider.get_schedule(airport, event, day)
            self._cache[key] = (time.monotonic(), result)
            self._cache.move_to_end(key)
            while len(self._cache) > self.max_entries:
                self._cache.popitem(last=False)
            return result
