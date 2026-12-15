import asyncio
import threading

import pytest

from tlc_plugin_sdk.host_requests import HostRequests, model_concurrency


def test_300_pending_replies_share_one_event_loop():
    async def check():
        events = []
        channel = HostRequests(events.append, threading.Event(), model_concurrency({"model_concurrency": 300}))
        calls = [asyncio.create_task(channel.call_async("ai.provider", {"row": i})) for i in range(301)]
        try:
            await asyncio.sleep(0)
            assert len(events) == 300
            for event in reversed(events):
                assert channel.answer(event["request_id"], {"result": event["payload"]["row"]})
            async with asyncio.timeout(2):
                while len(events) < 301:
                    await asyncio.sleep(0.005)
            channel.answer(events[-1]["request_id"], {"result": 300})
            assert await asyncio.gather(*calls) == list(range(301))
        finally:
            for task in calls:
                task.cancel()

    asyncio.run(check())


@pytest.mark.parametrize("value", [0, -1, True, "300", 1001])
def test_invalid_model_concurrency_is_refused(value):
    with pytest.raises(ValueError, match="concurrency"):
        model_concurrency({"model_concurrency": value})
