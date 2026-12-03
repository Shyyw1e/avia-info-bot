import asyncio
import csv
from dataclasses import replace
from datetime import date, datetime
from io import StringIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock

import httpx

from avia_bot.domain import (
    Flight, MSK, Preferences, ProviderError, StorageError, UserInputError,
    normalize_flight, resolve_date,
)
from avia_bot.presentation import filter_schedule, render_page, schedule_csv
from avia_bot.providers import CachedProvider, DemoProvider, YandexProvider, parse_flight
from avia_bot.storage import SettingsStore

DAY = date(2026, 12, 3)


def api_row(number='SU 100', event='departure'):
    return {event: '2026-12-03T10:00:00+03:00', 'terminal': 'B',
            'thread': {'number': number, 'title': 'Москва — Сочи',
                       'carrier': {'title': 'Авиакомпания'}}}


class DomainTests(unittest.TestCase):
    def test_dates(self):
        self.assertEqual(resolve_date('завтра', DAY), date(2026, 12, 4))
        self.assertEqual(resolve_date('today', DAY), DAY)
        self.assertEqual(resolve_date('2026-12-10', DAY), date(2026, 12, 10))

    def test_bad_dates(self):
        for value in ('yesterday', '2026-02-30', '2026-12-02', '2030-01-01', '2026-1-1'):
            with self.subTest(value=value), self.assertRaises(UserInputError):
                resolve_date(value, DAY)

    def test_normalize_flight(self):
        for value, expected in (('su 040', 'SU40'), ('SU040', 'SU40'),
                                ('5N 123', '5N123'), ('AFL 123', 'AFL123'), ('DP107A', 'DP107A')):
            with self.subTest(value=value):
                self.assertEqual(normalize_flight(value), expected)
        for value in ('hello', '123456', 'SU', 'SU 12345', 'SU\nX', 'x' * 30):
            with self.assertRaises(UserInputError):
                normalize_flight(value)

    def test_preferences_validation(self):
        self.assertEqual(Preferences().airport, 'SVO')
        for kwargs in ({'airport': 'LED'}, {'event': 'all'}, {'page_size': True},
                       {'page_size': 20}, {'date_spec': 'bad'}):
            with self.subTest(kwargs=kwargs), self.assertRaises(UserInputError):
                Preferences(**kwargs)


class StorageTests(unittest.TestCase):
    def test_persistence_and_separate_users(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'data/settings.sqlite3'
            store = SettingsStore(path)
            custom = Preferences('VKO', 'arrival', 'tomorrow', 10)
            store.save(1001, custom)
            self.assertEqual(SettingsStore(path).get(1001), custom)
            self.assertEqual(store.get(1002), Preferences())

    def test_upsert_and_forget(self):
        with TemporaryDirectory() as directory:
            store = SettingsStore(Path(directory) / 'settings.sqlite3')
            store.save(1, Preferences('DME'))
            store.save(1, Preferences('VKO'))
            self.assertEqual(store.get(1).airport, 'VKO')
            store.forget(1)
            self.assertEqual(store.get(1), Preferences())

    def test_broken_database(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'settings.sqlite3'
            path.write_text('broken')
            with self.assertRaises(StorageError):
                SettingsStore(path)

    def test_invalid_stored_preferences(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'settings.sqlite3'
            store = SettingsStore(path)
            store.save(1, Preferences())
            with sqlite3.connect(path) as connection:
                connection.execute("UPDATE preferences SET airport='INVALID' WHERE user_id=1")
            with self.assertRaises(StorageError):
                store.get(1)
            store.forget(1)
            self.assertEqual(store.get(1), Preferences())


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_request_contract_and_pagination(self):
        requests = []
        def handler(request):
            requests.append(request)
            offset = int(request.url.params['offset'])
            return httpx.Response(200, json={'schedule': [api_row(f'SU {100 + offset}')],
                                            'pagination': {'total': 2, 'offset': offset}})
        client = httpx.AsyncClient(base_url='https://test.invalid/',
                                    headers={'Authorization': 'test-key'}, transport=httpx.MockTransport(handler))
        provider = YandexProvider('test-key', client)
        try:
            result = await provider.get_schedule('SVO', 'departure', DAY)
            self.assertEqual(len(result.flights), 2)
            self.assertEqual([request.url.params['offset'] for request in requests], ['0', '1'])
            self.assertEqual(requests[0].url.params['system'], 'iata')
            self.assertEqual(requests[0].url.params['transport_types'], 'plane')
            self.assertEqual(requests[0].url.params['result_timezone'], 'Europe/Moscow')
            self.assertNotIn('apikey', requests[0].url.params)
            self.assertEqual(requests[0].headers['Authorization'], 'test-key')
            self.assertFalse(result.demo)
        finally:
            await provider.close()

    async def test_status_errors(self):
        for status in (401, 403, 429, 500):
            with self.subTest(status=status):
                async with httpx.AsyncClient(base_url='https://test.invalid/',
                    transport=httpx.MockTransport(lambda request: httpx.Response(status))) as client:
                    with self.assertRaises(ProviderError):
                        await YandexProvider('test', client).get_schedule('DME', 'arrival', DAY)

    async def test_timeout(self):
        def handler(request):
            raise httpx.ReadTimeout('timeout')
        async with httpx.AsyncClient(base_url='https://test.invalid/', transport=httpx.MockTransport(handler)) as client:
            with self.assertRaisesRegex(ProviderError, 'вовремя'):
                await YandexProvider('test', client).get_schedule('VKO', 'departure', DAY)

    async def test_bad_schema_and_pagination(self):
        cases = [{'schedule': 'bad'}, {'schedule': [], 'pagination': {'total': 1}},
                 {'schedule': [api_row()], 'pagination': {'total': True}},
                 {'schedule': [{}], 'pagination': {'total': 1}},
                 {'schedule': [], 'pagination': {'total': 999999}}]
        for payload in cases:
            with self.subTest(payload=payload):
                async with httpx.AsyncClient(base_url='https://test.invalid/',
                    transport=httpx.MockTransport(lambda request: httpx.Response(200, json=payload))) as client:
                    with self.assertRaises(ProviderError):
                        await YandexProvider('test', client).get_schedule('SVO', 'departure', DAY)

    async def test_empty_schedule(self):
        async with httpx.AsyncClient(base_url='https://test.invalid/', transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={'schedule': [], 'pagination': {'total': 0}}))) as client:
            schedule = await YandexProvider('test', client).get_schedule('SVO', 'departure', DAY)
            self.assertEqual(schedule.flights, ())

    async def test_timezones(self):
        row = api_row()
        row['departure'] = '2026-12-03T07:00:00Z'
        self.assertEqual(parse_flight(row, 'departure').scheduled.hour, 10)
        row['departure'] = '2026-12-03T10:00:00'
        self.assertEqual(parse_flight(row, 'departure').scheduled.utcoffset().total_seconds(), 10800)

    async def test_demo_all_airports_and_events(self):
        for airport in ('SVO', 'DME', 'VKO'):
            for event in ('arrival', 'departure'):
                schedule = await DemoProvider().get_schedule(airport, event, DAY)
                self.assertTrue(schedule.demo)
                self.assertEqual(len(schedule.flights), 6)
                self.assertEqual(schedule.flights[0].scheduled.date(), DAY)

    async def test_cache_and_ttl(self):
        source = DemoProvider()
        source.get_schedule = AsyncMock(wraps=source.get_schedule)
        cached = CachedProvider(source, ttl=60, max_entries=1)
        first = await cached.get_schedule('SVO', 'departure', DAY)
        self.assertIs(await cached.get_schedule('SVO', 'departure', DAY), first)
        self.assertEqual(source.get_schedule.call_count, 1)
        await cached.get_schedule('DME', 'departure', DAY)
        await cached.get_schedule('SVO', 'departure', DAY)
        self.assertEqual(source.get_schedule.call_count, 3)
        cached.ttl = 0
        await cached.get_schedule('SVO', 'departure', DAY)
        self.assertEqual(source.get_schedule.call_count, 4)

    async def test_failure_is_not_cached(self):
        source = DemoProvider()
        result = await source.get_schedule('SVO', 'departure', DAY)
        source.get_schedule = AsyncMock(side_effect=[ProviderError('API error'), result])
        cached = CachedProvider(source)
        with self.assertRaises(ProviderError):
            await cached.get_schedule('SVO', 'departure', DAY)
        self.assertEqual(await cached.get_schedule('SVO', 'departure', DAY), result)
        self.assertEqual(source.get_schedule.call_count, 2)


class PresentationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.schedule = await DemoProvider().get_schedule('SVO', 'departure', DAY)

    async def test_filters(self):
        self.assertEqual(len(filter_schedule(self.schedule, 'сочи').flights), 2)
        self.assertEqual(len(filter_schedule(self.schedule, 'SU100', by_number=True).flights), 1)
        self.assertEqual(len(filter_schedule(self.schedule, 'нет такого').flights), 0)

    async def test_pages_and_demo_label(self):
        first = render_page(self.schedule, 0, 5)
        second = render_page(self.schedule, 1, 5)
        self.assertIn('ДЕМОРЕЖИМ', first)
        self.assertIn('страница 1/2', first)
        self.assertIn('SU 105', second)
        with self.assertRaises(UserInputError):
            render_page(self.schedule, 2, 5)

    async def test_yandex_attribution(self):
        schedule = replace(self.schedule, demo=False, source='Яндекс Расписания')
        text = render_page(schedule, 0, 5)
        self.assertIn('Данные предоставлены сервисом Яндекс.Расписания', text)
        self.assertIn('https://rasp.yandex.ru/', text)

    async def test_csv_and_formula_escape(self):
        flight = replace(self.schedule.flights[0], route='=HYPERLINK("bad")')
        schedule = replace(self.schedule, flights=(flight,))
        rows = list(csv.reader(StringIO(schedule_csv(schedule).decode('utf-8-sig')), delimiter=';'))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][4][0], "'")
        self.assertEqual(rows[1][-1], 'True')

    async def test_telegram_length_bound(self):
        flight = Flight('A' * 40, 'X' * 250, 'Y' * 120, datetime.now(MSK), 'Z' * 40)
        schedule = replace(self.schedule, flights=(flight,) * 10)
        self.assertLess(len(render_page(schedule, 0, 10)), 4096)


if __name__ == '__main__':
    unittest.main()
