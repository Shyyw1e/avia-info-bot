"""Офлайн-проверка без токенов: python -m avia_bot.demo."""
import asyncio
from .domain import today_msk
from .presentation import render_page
from .providers import DemoProvider


async def main():
    schedule = await DemoProvider().get_schedule('SVO', 'departure', today_msk())
    print(render_page(schedule, 0, 5))


if __name__ == '__main__':
    asyncio.run(main())
