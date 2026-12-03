"""Фильтрация и текст/CSV, независимо от Telegram API."""
import csv
from dataclasses import replace
from io import StringIO
import math

from .domain import AIRPORTS, EVENTS, Schedule, UserInputError, normalize_flight


SOURCE_LINK = 'https://rasp.yandex.ru/'
YANDEX_ATTRIBUTION = 'Данные предоставлены сервисом Яндекс.Расписания'


def filter_schedule(schedule: Schedule, query: str, by_number: bool = False) -> Schedule:
    if not query.strip() or len(query) > 100:
        raise UserInputError('Введите номер рейса или направление длиной до 100 символов.')
    if by_number:
        needle = normalize_flight(query)
        def matches(flight):
            try:
                return normalize_flight(flight.number) == needle
            except UserInputError:
                return False
    else:
        needle = query.strip().casefold()
        def matches(flight):
            return needle in flight.route.casefold() or needle in flight.carrier.casefold()
    return replace(schedule, flights=tuple(f for f in schedule.flights if matches(f)))


def render_page(schedule: Schedule, page: int, page_size: int) -> str:
    pages = max(1, math.ceil(len(schedule.flights) / page_size))
    if not 0 <= page < pages:
        raise UserInputError('Такой страницы нет. Получите расписание заново.')
    lines = []
    if schedule.demo:
        lines.append('⚠️ ДЕМОРЕЖИМ — вымышленные рейсы, не использовать для поездки.\n')
    lines.append(f'{EVENTS[schedule.event]} · {AIRPORTS[schedule.airport]} ({schedule.airport})')
    lines.append(f'Дата: {schedule.day:%d.%m.%Y} · всё время МСК (UTC+3)')
    lines.append(f'Найдено: {len(schedule.flights)} · страница {page + 1}/{pages}\n')
    for flight in schedule.flights[page * page_size:(page + 1) * page_size]:
        lines.append(f'{flight.scheduled:%H:%M} · {flight.number[:20]}\n{flight.route[:100]}\n'
                     f'{flight.carrier[:60]} · терминал: {flight.terminal[:20]}\n')
    if not schedule.flights:
        lines.append('Рейсы по этому запросу не найдены. Проверьте аэропорт, дату и тип рейсов.\n')
    lines.append(f'Получено: {schedule.fetched_at:%d.%m.%Y %H:%M} МСК')
    lines.append('Плановое расписание; фактические задержки и выходы на посадку не предоставляются.')
    lines.append(f'Источник: {schedule.source}')
    if not schedule.demo:
        lines.append(YANDEX_ATTRIBUTION)
        lines.append(SOURCE_LINK)
    return '\n'.join(lines)


def schedule_csv(schedule: Schedule) -> bytes:
    stream = StringIO(newline='')
    writer = csv.writer(stream, delimiter=';')
    writer.writerow(('airport', 'event', 'date', 'number', 'route', 'carrier',
                     'scheduled_msk', 'terminal', 'source', 'demo'))
    for flight in schedule.flights:
        # CSV может открываться в Excel: внешние строки не должны становиться формулами.
        safe = lambda value: "'" + value if value.startswith(('=', '+', '-', '@', '\t', '\r')) else value
        writer.writerow((schedule.airport, schedule.event, schedule.day.isoformat(),
                         safe(flight.number), safe(flight.route), safe(flight.carrier),
                         flight.scheduled.isoformat(), safe(flight.terminal), schedule.source, schedule.demo))
    return stream.getvalue().encode('utf-8-sig')
