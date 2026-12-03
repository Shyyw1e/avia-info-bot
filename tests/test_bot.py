from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from avia_bot.bot import FlightBot
from avia_bot.domain import ProviderError
from avia_bot.providers import CachedProvider, DemoProvider
from avia_bot.storage import SettingsStore


def update_for(user_id=101, text='', chat_type='private', callback=None):
    message = SimpleNamespace(text=text, reply_text=AsyncMock(), reply_document=AsyncMock(), reply_photo=AsyncMock())
    query = None if callback is None else SimpleNamespace(data=callback, answer=AsyncMock(), edit_message_text=AsyncMock())
    return SimpleNamespace(effective_user=SimpleNamespace(id=user_id),
                           effective_chat=SimpleNamespace(type=chat_type),
                           effective_message=message, callback_query=query)


class BotTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = TemporaryDirectory()
        self.store = SettingsStore(Path(self.directory.name) / 'preferences.sqlite3')
        self.bot = FlightBot(self.store, CachedProvider(DemoProvider()))
        self.context = SimpleNamespace(args=[], user_data={})

    async def asyncTearDown(self):
        await self.bot.provider.close()
        self.directory.cleanup()

    async def test_start_and_board(self):
        update = update_for()
        await self.bot.start(update, self.context)
        self.assertIn('ДЕМОРЕЖИМ', update.effective_message.reply_text.call_args.args[0])
        await self.bot.board(update, self.context)
        self.assertIn('страница 1/2', update.effective_message.reply_text.call_args.args[0])

    async def test_settings_are_saved(self):
        update = update_for(callback='set:airport:VKO')
        await self.bot.callback(update, self.context)
        self.assertEqual(self.store.get(101).airport, 'VKO')
        self.assertEqual(self.store.get(102).airport, 'SVO')
        update.callback_query.data = 'set:event:arrival'
        await self.bot.callback(update, self.context)
        self.assertEqual(self.store.get(101).event, 'arrival')

    async def test_flight_text_dialog_and_bad_input(self):
        update = update_for(text='🔎 Найти рейс')
        await self.bot.text(update, self.context)
        self.assertEqual(self.context.user_data['awaiting'], 'flight')
        update.effective_message.text = 'incorrect'
        await self.bot.text(update, self.context)
        self.assertIn('Не удалось', update.effective_message.reply_text.call_args.args[0])
        update.effective_message.text = 'SU 100'
        await self.bot.text(update, self.context)
        self.assertIn('Найдено: 1', update.effective_message.reply_text.call_args.args[0])
        self.assertNotIn('awaiting', self.context.user_data)

    async def test_date_dialog(self):
        update = update_for(text='📅 Дата')
        await self.bot.text(update, self.context)
        update.effective_message.text = 'завтра'
        await self.bot.text(update, self.context)
        self.assertEqual(self.store.get(101).date_spec, 'tomorrow')

    async def test_page_ownership_and_stale_query(self):
        update = update_for()
        await self.bot.board(update, self.context)
        view = self.bot.views[101]
        page = update_for(callback=f'page:101:{view.token}:1')
        await self.bot.callback(page, self.context)
        self.assertIn('страница 2/2', page.callback_query.edit_message_text.call_args.args[0])
        other = update_for(102, callback=f'page:101:{view.token}:1')
        await self.bot.callback(other, self.context)
        other.callback_query.edit_message_text.assert_not_called()
        await self.bot.board(update, self.context)
        await self.bot.callback(page, self.context)
        self.assertIn('заменена', page.effective_message.reply_text.call_args.args[0])

    async def test_provider_error_is_handled(self):
        self.bot.provider.get_schedule = AsyncMock(side_effect=ProviderError('Лимит запросов'))
        update = update_for()
        await self.bot.board(update, self.context)
        self.assertIn('Лимит запросов', update.effective_message.reply_text.call_args.args[0])

    async def test_export_and_forget(self):
        update = update_for()
        await self.bot.board(update, self.context)
        await self.bot.export(update, self.context)
        update.effective_message.reply_document.assert_awaited_once()
        self.context.args = ['DME']
        await self.bot.airport(update, self.context)
        await self.bot.forget(update, self.context)
        self.assertEqual(self.store.get(101).airport, 'SVO')
        self.assertNotIn(101, self.bot.views)

    async def test_yandex_export_is_disabled(self):
        update = update_for()
        await self.bot.board(update, self.context)
        self.bot.views[101].schedule = replace(self.bot.views[101].schedule,
                                               demo=False, source='Яндекс Расписания')
        await self.bot.export(update, self.context)
        update.effective_message.reply_document.assert_not_called()
        self.assertIn('отключён', update.effective_message.reply_text.call_args.args[0])

    async def test_no_export_without_view(self):
        update = update_for()
        await self.bot.export(update, self.context)
        update.effective_message.reply_document.assert_not_called()
        self.assertIn('устарела', update.effective_message.reply_text.call_args.args[0])

    async def test_group_chat_is_rejected(self):
        update = update_for(chat_type='group')
        await self.bot.board(update, self.context)
        self.assertEqual(self.bot.views, {})
        self.assertIn('личном', update.effective_message.reply_text.call_args.args[0])

    async def test_stats_and_analysis(self):
        update = update_for()
        await self.bot.board(update, self.context)
        await self.bot.stats(update, self.context)
        self.assertIn('6 рейсов', update.effective_message.reply_text.call_args.args[0])
        await self.bot.analysis(update, self.context)
        update.effective_message.reply_photo.assert_awaited_once()
        self.assertIn('OurAirports', update.effective_message.reply_text.call_args.args[0])

    async def test_cancel(self):
        update = update_for()
        self.context.user_data['awaiting'] = 'date'
        await self.bot.cancel(update, self.context)
        self.assertEqual(self.context.user_data, {})


if __name__ == '__main__':
    unittest.main()
