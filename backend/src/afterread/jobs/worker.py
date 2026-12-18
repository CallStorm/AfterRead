import asyncio
import signal
import sys

from afterread.jobs.dispatch import open_oban


async def main() -> None:
    stop = asyncio.Event()
    if sys.platform != "win32":
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)

    async with open_oban(consume=True):
        await stop.wait()


if __name__ == "__main__":
    asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)
