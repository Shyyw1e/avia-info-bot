"""Явный сигнал готовности после фактического старта PTB Application."""
from telegram.ext import Application


class StatusApplication(Application):
    async def start(self):
        await super().start()
        print('Бот запущен. Откройте личный чат с ботом и отправьте /start.', flush=True)
