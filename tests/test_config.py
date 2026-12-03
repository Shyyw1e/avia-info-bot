from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from avia_bot.bot import build_application
from avia_bot.config import Config, ConfigError


class ConfigTests(unittest.TestCase):
    @patch('avia_bot.config.load_dotenv')
    def test_requires_telegram_token(self, load):
        with patch.dict('os.environ', {}, clear=True), self.assertRaises(ConfigError):
            Config.load()

    @patch('avia_bot.config.load_dotenv')
    def test_yandex_key_is_required(self, load):
        with patch.dict('os.environ', {'TELEGRAM_BOT_TOKEN': 'test-token'}, clear=True):
            with self.assertRaises(ConfigError):
                Config.load()

    @patch('avia_bot.config.load_dotenv')
    def test_explicit_demo_mode(self, load):
        with patch.dict('os.environ', {'TELEGRAM_BOT_TOKEN': 'test-token', 'FLIGHT_PROVIDER': 'demo'}, clear=True):
            config = Config.load()
        self.assertEqual(config.provider, 'demo')
        self.assertTrue(config.database.is_absolute())

    @patch('avia_bot.config.load_dotenv')
    def test_bad_provider(self, load):
        with patch.dict('os.environ', {'TELEGRAM_BOT_TOKEN': 'test-token', 'FLIGHT_PROVIDER': 'unknown'}, clear=True):
            with self.assertRaises(ConfigError):
                Config.load()


class ApplicationTests(unittest.IsolatedAsyncioTestCase):
    async def test_build_without_network(self):
        with TemporaryDirectory() as directory:
            config = SimpleNamespace(telegram_token='123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ_123456789',
                provider='demo', yandex_key='', database=Path(directory) / 'settings.sqlite3')
            application = build_application(config)
            self.assertIn('controller', application.bot_data)
            self.assertGreater(len(application.handlers[0]), 10)
            await application.bot_data['controller'].provider.close()


if __name__ == '__main__':
    unittest.main()
