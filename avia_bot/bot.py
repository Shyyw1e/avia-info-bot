"""Telegram UI: команды, кнопки, текстовый ввод, пользовательские настройки."""
from dataclasses import dataclass, replace
from functools import wraps
from io import BytesIO
import json
import logging
import math
from pathlib import Path
import time
from uuid import uuid4

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

from .domain import (
    AIRPORTS, EVENTS, Preferences, ProviderError, Schedule, StorageError,
    UserInputError, normalize_flight, resolve_date,
)
from .presentation import SOURCE_LINK, YANDEX_ATTRIBUTION, filter_schedule, render_page, schedule_csv
from .providers import CachedProvider, DemoProvider, YandexProvider
from .storage import SettingsStore
from .lifecycle import StatusApplication

ROOT = Path(__file__).resolve().parents[1]
KEYBOARD = ReplyKeyboardMarkup([
    ['✈️ Вылеты', '🛬 Прилёты'], ['🔎 Найти рейс', '📅 Дата'],
    ['⚙️ Настройки', '📊 Аналитика'],
], resize_keyboard=True)
HELP = '''Я показываю плановое расписание SVO, DME и VKO.

/board — расписание по вашим настройкам
/airport SVO — выбрать SVO, DME или VKO
/date завтра — сегодня, завтра или YYYY-MM-DD
/flight SU 100 — точный поиск номера в выбранном расписании
/find Сочи — поиск по маршруту или авиакомпании
/settings — аэропорт, тип рейсов, дата, размер страницы
/export — CSV последней демовыдачи (до 10 минут)
/stats — сводка последней выдачи
/analysis — исследование открытого датасета аэропортов
/forget — удалить настройки и временную выдачу
/cancel — отменить ожидаемый ввод
/help — эта справка

Можно нажимать кнопки или просто отправить номер рейса / название города.
Всё время — МСК (UTC+3). Поиск ограничен выбранными аэропортом, датой и типом рейсов.
Фактические задержки, отмены и выходы на посадку API расписания не предоставляет.'''


def guarded(method):
    @wraps(method)
    async def wrapped(self, update, context):
        if update.effective_user is None or update.effective_message is None:
            return
        if update.effective_chat is None or update.effective_chat.type != 'private':
            if update.callback_query:
                await update.callback_query.answer('Откройте личный чат с ботом.', show_alert=True)
            else:
                await update.effective_message.reply_text('Бот работает в личном чате. Откройте его профиль и нажмите «Начать».')
            return
        try:
            return await method(self, update, context)
        except (UserInputError, ProviderError, StorageError) as exc:
            await update.effective_message.reply_text(f'Не удалось выполнить запрос: {exc}')
    return wrapped


@dataclass
class View:
    token: str
    schedule: Schedule
    page_size: int
    created: float


class FlightBot:
    def __init__(self, store, provider):
        self.store = store
        self.provider = provider
        self.views = {}

    def _preferences(self, update):
        return self.store.get(update.effective_user.id)

    def _view(self, user_id):
        view = self.views.get(user_id)
        if view is None or time.monotonic() - view.created > 600:
            self.views.pop(user_id, None)
            raise UserInputError('Выдача устарела. Выполните /board или новый поиск.')
        return view

    def _page_keyboard(self, user_id, view, page):
        count = max(1, math.ceil(len(view.schedule.flights) / view.page_size))
        buttons = []
        if page:
            buttons.append(InlineKeyboardButton('← Назад', callback_data=f'page:{user_id}:{view.token}:{page - 1}'))
        if page + 1 < count:
            buttons.append(InlineKeyboardButton('Далее →', callback_data=f'page:{user_id}:{view.token}:{page + 1}'))
        return InlineKeyboardMarkup([buttons]) if buttons else None

    async def _show_schedule(self, update, query='', by_number=False):
        preferences = self._preferences(update)
        day = resolve_date(preferences.date_spec)
        schedule = await self.provider.get_schedule(preferences.airport, preferences.event, day)
        if query:
            schedule = filter_schedule(schedule, query, by_number)
        now = time.monotonic()
        for user_id in list(self.views):
            if now - self.views[user_id].created > 600:
                del self.views[user_id]
        if len(self.views) >= 256:
            del self.views[min(self.views, key=lambda uid: self.views[uid].created)]
        view = View(uuid4().hex, schedule, preferences.page_size, now)
        self.views[update.effective_user.id] = view
        await update.effective_message.reply_text(render_page(schedule, 0, view.page_size),
            reply_markup=self._page_keyboard(update.effective_user.id, view, 0))

    @guarded
    async def start(self, update, context):
        context.user_data.pop('awaiting', None)
        intro = '✈️ Справочник авиарейсов Москвы\n'
        if isinstance(self.provider.provider, DemoProvider):
            intro += '\n⚠️ Включён ДЕМОРЕЖИМ: данные вымышленные.\n'
        attribution = '' if isinstance(self.provider.provider, DemoProvider) else f'\n\n{YANDEX_ATTRIBUTION}\n{SOURCE_LINK}'
        await update.effective_message.reply_text(intro + '\n' + HELP + attribution, reply_markup=KEYBOARD)

    @guarded
    async def board(self, update, context):
        context.user_data.pop('awaiting', None)
        await self._show_schedule(update)

    @guarded
    async def settings(self, update, context):
        preferences = self._preferences(update)
        keyboard = [
            [InlineKeyboardButton(code, callback_data=f'set:airport:{code}') for code in AIRPORTS],
            [InlineKeyboardButton('Вылеты', callback_data='set:event:departure'),
             InlineKeyboardButton('Прилёты', callback_data='set:event:arrival')],
            [InlineKeyboardButton('Сегодня', callback_data='set:date_spec:today'),
             InlineKeyboardButton('Завтра', callback_data='set:date_spec:tomorrow')],
            [InlineKeyboardButton('5 на странице', callback_data='set:page_size:5'),
             InlineKeyboardButton('10 на странице', callback_data='set:page_size:10')],
        ]
        await update.effective_message.reply_text(
            f'Настройки\nАэропорт: {preferences.airport} ({AIRPORTS[preferences.airport]})\n'
            f'Рейсы: {EVENTS[preferences.event]}\nДата: {preferences.date_spec}\n'
            f'Размер страницы: {preferences.page_size}\n\n'
            'Изменения сохраняются в SQLite и действуют после перезапуска.\n'
            'Произвольная дата: /date YYYY-MM-DD. Удаление настроек: /forget.'
            + ('' if isinstance(self.provider.provider, DemoProvider) else f'\n\n{YANDEX_ATTRIBUTION}\n{SOURCE_LINK}'),
            reply_markup=InlineKeyboardMarkup(keyboard))

    @guarded
    async def airport(self, update, context):
        if not context.args:
            await self.settings(update, context)
            return
        if len(context.args) != 1:
            raise UserInputError('Пример: /airport SVO.')
        preferences = replace(self._preferences(update), airport=context.args[0].upper())
        self.store.save(update.effective_user.id, preferences)
        self.views.pop(update.effective_user.id, None)
        await update.effective_message.reply_text(f'Аэропорт сохранён: {preferences.airport}. Расписание: /board.')

    async def _set_date(self, update, value):
        day = resolve_date(value)
        keyword = value.strip().lower()
        spec = {'сегодня': 'today', 'завтра': 'tomorrow'}.get(keyword, keyword)
        preferences = replace(self._preferences(update), date_spec=spec)
        self.store.save(update.effective_user.id, preferences)
        self.views.pop(update.effective_user.id, None)
        await update.effective_message.reply_text(f'Дата сохранена: {day:%d.%m.%Y}. Расписание: /board.')

    @guarded
    async def date_command(self, update, context):
        if not context.args:
            context.user_data['awaiting'] = 'date'
            await update.effective_message.reply_text('Введите сегодня, завтра или дату YYYY-MM-DD. Отмена: /cancel.')
        else:
            await self._set_date(update, ' '.join(context.args))
            context.user_data.pop('awaiting', None)

    @guarded
    async def flight(self, update, context):
        if not context.args:
            context.user_data['awaiting'] = 'flight'
            await update.effective_message.reply_text('Введите номер, например SU 100. Отмена: /cancel.')
        else:
            query = ' '.join(context.args)
            normalize_flight(query)
            await self._show_schedule(update, query, by_number=True)
            context.user_data.pop('awaiting', None)

    @guarded
    async def find(self, update, context):
        if not context.args:
            raise UserInputError('Пример: /find Сочи. Также можно отправить город обычным сообщением.')
        await self._show_schedule(update, ' '.join(context.args))

    @guarded
    async def text(self, update, context):
        value = update.effective_message.text.strip()
        if value in ('✈️ Вылеты', '🛬 Прилёты'):
            event = 'departure' if value.startswith('✈') else 'arrival'
            self.store.save(update.effective_user.id, replace(self._preferences(update), event=event))
            context.user_data.pop('awaiting', None)
            await self._show_schedule(update)
        elif value == '⚙️ Настройки':
            context.user_data.pop('awaiting', None)
            await self.settings(update, context)
        elif value == '📊 Аналитика':
            await self.analysis(update, context)
        elif value in ('🔎 Найти рейс', '📅 Дата'):
            context.args = []
            if value.startswith('🔎'):
                await self.flight(update, context)
            else:
                await self.date_command(update, context)
        elif context.user_data.get('awaiting') == 'date':
            await self._set_date(update, value)
            context.user_data.pop('awaiting', None)
        elif context.user_data.get('awaiting') == 'flight':
            normalize_flight(value)
            await self._show_schedule(update, value, by_number=True)
            context.user_data.pop('awaiting', None)
        else:
            try:
                normalize_flight(value)
            except UserInputError:
                await self._show_schedule(update, value)
            else:
                await self._show_schedule(update, value, by_number=True)

    @guarded
    async def callback(self, update, context):
        query = update.callback_query
        await query.answer()
        parts = (query.data or '').split(':')
        if len(parts) == 3 and parts[0] == 'set':
            _, field, value = parts
            if field not in ('airport', 'event', 'date_spec', 'page_size'):
                raise UserInputError('Неизвестная настройка.')
            if field == 'page_size':
                if value not in ('5', '10'):
                    raise UserInputError('Размер страницы: 5 или 10.')
                value = int(value)
            if field == 'date_spec':
                resolve_date(value)
            preferences = replace(self._preferences(update), **{field: value})
            self.store.save(update.effective_user.id, preferences)
            self.views.pop(update.effective_user.id, None)
            context.user_data.pop('awaiting', None)
            await self.settings(update, context)
        elif len(parts) == 4 and parts[0] == 'page':
            _, owner, token, page_text = parts
            if owner != str(update.effective_user.id) or not page_text.isdigit():
                raise UserInputError('Эта кнопка относится к другому запросу.')
            view = self._view(update.effective_user.id)
            if token != view.token:
                raise UserInputError('Выдача заменена новым запросом. Выполните /board.')
            page = int(page_text)
            await query.edit_message_text(render_page(view.schedule, page, view.page_size),
                reply_markup=self._page_keyboard(update.effective_user.id, view, page))
        else:
            raise UserInputError('Кнопка устарела. Откройте /settings или /board.')

    @guarded
    async def export(self, update, context):
        view = self._view(update.effective_user.id)
        if not view.schedule.demo:
            raise UserInputError('CSV-экспорт данных Яндекс Расписаний отключён из-за ограничений условий API. '
                                 'Расписание доступно через /board, экспорт — в явном деморежиме.')
        document = BytesIO(schedule_csv(view.schedule))
        await update.effective_message.reply_document(document,
            filename=f'{view.schedule.airport}_{view.schedule.day.isoformat()}_{view.schedule.event}.csv',
            caption='Последняя выдача. Время МСК. ' + ('ДЕМО: вымышленные рейсы.' if view.schedule.demo else 'Источник: Яндекс Расписания.'))

    @guarded
    async def stats(self, update, context):
        from collections import Counter
        view = self._view(update.effective_user.id)
        carriers = Counter(f.carrier for f in view.schedule.flights)
        lines = [f'Сводка последней выдачи: {len(view.schedule.flights)} рейсов.']
        if view.schedule.demo:
            lines.append('⚠️ ДЕМО: вымышленные данные.')
        lines.extend(f'{name[:80]}: {count}' for name, count in carriers.most_common(10))
        await update.effective_message.reply_text('\n'.join(lines))

    @guarded
    async def analysis(self, update, context):
        try:
            results = json.loads((ROOT / 'analysis/results/summary.json').read_text(encoding='utf-8'))
            text = (f'OurAirports: российские аэропорты с регулярным обслуживанием.\n'
                    f'После подготовки: {results["n"]} аэропортов.\n'
                    f'Корреляция широты и высоты: r = {results["pearson_r"]:.3f}.\n'
                    f'Перестановочный p-value = {results["permutation_p"]:.5f}.\n'
                    f'{results["conclusion"]}\n\n'
                    'Это исследование географии аэропортов, а не текущих рейсов и задержек.\n'
                    'Источник: https://ourairports.com/data/; подробности в отчёте проекта.')
            await update.effective_message.reply_text(text)
            with (ROOT / 'analysis/results/latitude_elevation.png').open('rb') as picture:
                await update.effective_message.reply_photo(picture, caption='Широта и высота над уровнем моря; снимок OurAirports.')
        except (OSError, ValueError, KeyError) as exc:
            raise ProviderError('Файлы исследования отсутствуют или повреждены. Владелец может выполнить python analysis/analyze.py.') from exc

    @guarded
    async def forget(self, update, context):
        self.store.forget(update.effective_user.id)
        self.views.pop(update.effective_user.id, None)
        context.user_data.clear()
        await update.effective_message.reply_text('Настройки и временная выдача удалены. Следующий запрос использует значения по умолчанию.')

    @guarded
    async def cancel(self, update, context):
        context.user_data.pop('awaiting', None)
        await update.effective_message.reply_text('Ввод отменён. /board — расписание; /settings — настройки.')


async def on_error(update, context):
    # Не записываем сырой Update, ключи или HTTP URL с Telegram-токеном в лог.
    logging.error('Ошибка обработчика: %s', type(context.error).__name__)
    if isinstance(update, Update) and update.effective_message:
        try:
            await update.effective_message.reply_text('Временная ошибка. Повторите запрос немного позже.')
        except TelegramError:
            pass


def build_application(config):
    provider = CachedProvider(DemoProvider() if config.provider == 'demo' else YandexProvider(config.yandex_key))
    bot = FlightBot(SettingsStore(config.database), provider)

    async def initialize(application):
        print('Telegram: бот подтверждён. Настройка команд меню…', flush=True)
        await application.bot.set_my_commands([BotCommand(name, title) for name, title in (
            ('start', 'Начать'), ('board', 'Расписание'), ('flight', 'Найти рейс'),
            ('find', 'Поиск направления'), ('settings', 'Настройки'), ('airport', 'Аэропорт'),
            ('date', 'Дата'), ('export', 'CSV'), ('stats', 'Сводка'),
            ('analysis', 'Анализ данных'), ('forget', 'Удалить настройки'), ('help', 'Помощь'),
        )])
        print('Меню настроено. Запуск получения сообщений…', flush=True)

    async def shutdown(application):
        await provider.close()

    application = (Application.builder().application_class(StatusApplication).token(config.telegram_token).concurrent_updates(False)
                   .connect_timeout(10).read_timeout(20)
                   .get_updates_connect_timeout(10).get_updates_read_timeout(40)
                   .post_init(initialize).post_shutdown(shutdown).build())
    commands = {'start': bot.start, 'help': bot.start, 'board': bot.board,
                'settings': bot.settings, 'airport': bot.airport, 'date': bot.date_command,
                'flight': bot.flight, 'find': bot.find, 'export': bot.export,
                'stats': bot.stats, 'analysis': bot.analysis, 'forget': bot.forget, 'cancel': bot.cancel}
    for name, handler in commands.items():
        application.add_handler(CommandHandler(name, handler))
    application.add_handler(CallbackQueryHandler(bot.callback))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, bot.text))
    application.add_handler(MessageHandler(filters.COMMAND, bot.cancel))
    application.add_error_handler(on_error)
    application.bot_data['controller'] = bot
    return application
