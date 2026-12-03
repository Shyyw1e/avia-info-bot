"""Модель, настройки и проверка пользовательского ввода без Telegram и HTTP."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import re

MSK = timezone(timedelta(hours=3), 'МСК')
AIRPORTS = {'SVO': 'Шереметьево', 'DME': 'Домодедово', 'VKO': 'Внуково'}
EVENTS = {'departure': 'Вылеты', 'arrival': 'Прилёты'}


class UserInputError(ValueError):
    """Некорректный пользовательский запрос."""


class ProviderError(Exception):
    """Не удалось получить или разобрать расписание."""


class StorageError(Exception):
    """Не удалось прочитать или сохранить пользовательские настройки."""


def today_msk() -> date:
    return datetime.now(MSK).date()


def resolve_date(value: str, today: date | None = None) -> date:
    today = today or today_msk()
    keywords = {'today': 0, 'сегодня': 0, 'tomorrow': 1, 'завтра': 1}
    value = value.strip().lower()
    if value in keywords:
        return today + timedelta(days=keywords[value])
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value, flags=re.ASCII):
        raise UserInputError('Дата: YYYY-MM-DD, сегодня или завтра.')
    try:
        result = date.fromisoformat(value)
    except ValueError as exc:
        raise UserInputError('Такой календарной даты нет.') from exc
    if not today <= result <= today + timedelta(days=365):
        raise UserInputError('Выберите дату от сегодня до года вперёд. Наличие расписания зависит от API.')
    return result


def normalize_flight(value: str) -> str:
    if len(value) > 24:
        raise UserInputError('Пример номера рейса: SU 1234.')
    match = re.fullmatch(r'([A-Z]{3}|[A-Z0-9]{2})\s*([0-9]{1,4})([A-Z]?)', value.strip().upper(), re.ASCII)
    if not match or not any(c.isalpha() for c in match[1]):
        raise UserInputError('Пример номера рейса: SU 1234, DP 107 или 5N 123.')
    return f'{match[1]}{int(match[2])}{match[3]}'


@dataclass(frozen=True)
class Preferences:
    airport: str = 'SVO'
    event: str = 'departure'
    date_spec: str = 'today'
    page_size: int = 5

    def __post_init__(self):
        if self.airport not in AIRPORTS:
            raise UserInputError('Аэропорт: SVO, DME или VKO.')
        if self.event not in EVENTS:
            raise UserInputError('Направление: departure или arrival.')
        if type(self.page_size) is not int or self.page_size not in (5, 10):
            raise UserInputError('Размер страницы: 5 или 10 рейсов.')
        # Конкретная сохранённая дата может устареть: допустимость запроса
        # проверяется отдельно в resolve_date(), чтобы настройки можно было исправить.
        if self.date_spec not in ('today', 'tomorrow'):
            try:
                if date.fromisoformat(self.date_spec).isoformat() != self.date_spec:
                    raise ValueError
            except (TypeError, ValueError) as exc:
                raise UserInputError('Неверный формат даты в настройках.') from exc


@dataclass(frozen=True)
class Flight:
    number: str
    route: str
    carrier: str
    scheduled: datetime
    terminal: str


@dataclass(frozen=True)
class Schedule:
    airport: str
    event: str
    day: date
    flights: tuple[Flight, ...]
    fetched_at: datetime
    source: str
    demo: bool = False
