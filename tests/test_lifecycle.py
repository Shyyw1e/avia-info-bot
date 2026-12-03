import io
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from telegram.error import NetworkError
from avia_bot.bot import build_application
from avia_bot.lifecycle import StatusApplication


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = TemporaryDirectory()
        config = SimpleNamespace(telegram_token='123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ_123456789',
            provider='demo', yandex_key='', database=Path(self.directory.name) / 'settings.sqlite3')
        self.application = build_application(config)

    async def asyncTearDown(self):
        await self.application.bot_data['controller'].provider.close()
        self.directory.cleanup()

    async def test_ready_message_after_successful_start(self):
        self.assertIsInstance(self.application, StatusApplication)
        with patch('telegram.ext.Application.start', new_callable=AsyncMock) as start:
            with patch('sys.stdout', new_callable=io.StringIO) as output:
                await self.application.start()
        start.assert_awaited_once()
        self.assertIn('Бот запущен', output.getvalue())
        self.assertIn('/start', output.getvalue())

    async def test_no_ready_message_if_start_fails(self):
        with patch('telegram.ext.Application.start', new_callable=AsyncMock,
                   side_effect=NetworkError('test failure')):
            with patch('sys.stdout', new_callable=io.StringIO) as output:
                with self.assertRaises(NetworkError):
                    await self.application.start()
        self.assertNotIn('Бот запущен', output.getvalue())


if __name__ == '__main__':
    unittest.main()
