import io
import logging
from unittest.mock import Mock, patch
import unittest

from telegram.error import Conflict, InvalidToken, NetworkError, TimedOut
from avia_bot.__main__ import SafeNetworkLog, main


class StartupTests(unittest.TestCase):
    def run_with_failure(self, failure):
        application = Mock()
        application.run_polling.side_effect = failure
        with patch('avia_bot.__main__.Config.load', return_value=Mock()):
            with patch('avia_bot.__main__.build_application', return_value=application):
                with patch('sys.stderr', new_callable=io.StringIO) as error:
                    with patch('sys.stdout', new_callable=io.StringIO):
                        result = main()
        self.assertEqual(result, 1)
        self.assertNotIn('Traceback', error.getvalue())
        self.assertEqual(application.run_polling.call_args.kwargs['bootstrap_retries'], 3)
        return error.getvalue()

    def test_timeout_message_points_to_telegram(self):
        text = self.run_with_failure(TimedOut())
        self.assertIn('api.telegram.org', text)
        self.assertIn('не относится', text)

    def test_invalid_token_message(self):
        self.assertIn('отклонил токен', self.run_with_failure(InvalidToken('invalid')))

    def test_conflict_message(self):
        self.assertIn('другую копию', self.run_with_failure(Conflict('conflict')))

    def test_network_message(self):
        self.assertIn('DNS', self.run_with_failure(NetworkError('network')))

    def test_network_log_does_not_expose_exception(self):
        secret = 'PRIVATE_TEST_TOKEN'
        record = logging.LogRecord('telegram.ext._utils.networkloop', logging.ERROR,
                                   '', 0, 'Request failed %s', (secret,),
                                   (RuntimeError, RuntimeError(secret), None))
        self.assertTrue(SafeNetworkLog().filter(record))
        self.assertNotIn(secret, logging.Formatter().format(record))
        self.assertIsNone(record.exc_info)


if __name__ == '__main__':
    unittest.main()
