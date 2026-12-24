"""Run the Vercel code paths against a local database and the SDK's queue emulator."""

import os
from contextlib import asynccontextmanager
from unittest.mock import patch

from vercel.queue.embedded import embedded_queue_service

from app import cloud, subscriber  # noqa: F401
from app.main import app, lifespan


@asynccontextmanager
async def hosted(application):
    with patch.dict(os.environ, DISPATCH_MODE="vercel"):
        async with embedded_queue_service() as service:
            with patch.object(cloud, "send", service.get_async_client().send):
                async with lifespan(application):
                    yield


app.router.lifespan_context = hosted
