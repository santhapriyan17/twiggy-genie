"""Event loop factory for uvicorn: `--loop app.eventloop:selector_loop_factory`.

psycopg's async mode cannot run on Windows' default ProactorEventLoop, and uvicorn picks the Proactor loop on
Windows. uvicorn calls a custom loop setting directly as the loop factory; this one always returns a selector loop
(the default on Linux anyway), so local Windows runs and the test servers behave like the container.
"""

from __future__ import annotations

import asyncio
import selectors


def selector_loop_factory() -> asyncio.AbstractEventLoop:
    return asyncio.SelectorEventLoop(selectors.SelectSelector())
