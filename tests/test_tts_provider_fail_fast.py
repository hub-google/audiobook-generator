import asyncio
from unittest.mock import patch

import pytest
from src import tts_ms


@pytest.mark.parametrize("status", [401, 403, 429])
def test_service_rejection_is_not_retried_or_rephrased(tmp_path, status):
    calls = []

    class Rejected(Exception):
        def __init__(self):
            self.status = status

    class Client:
        def __init__(self, *args, **kwargs):
            calls.append(args)

        async def save(self, path):
            raise Rejected()

    async def run():
        with patch.object(tts_ms.edge_tts, "Communicate", Client):
            with pytest.raises(tts_ms.TTSServiceUnavailable, match=str(status)):
                await tts_ms._generate_one_segment(
                    asyncio.Semaphore(1), "測試文字",
                    str(tmp_path / "segment.mp3"), str(tmp_path / "segment.wav"),
                    "test", "zh-CN-YunjianNeural",
                )

    asyncio.run(run())
    assert len(calls) == 1
    assert not (tmp_path / "segment.wav").exists()


def test_chapter_cancels_pending_segments_on_service_rejection(tmp_path):
    calls = []

    class Rejected(Exception):
        status = 403

    class Client:
        def __init__(self, *args, **kwargs):
            calls.append(args)

        async def save(self, path):
            raise Rejected()

    async def run():
        with patch.object(tts_ms.edge_tts, "Communicate", Client):
            with pytest.raises(tts_ms.TTSServiceUnavailable):
                await tts_ms._process_chapter_async(
                    ["這是第一段。", "這是第二段。", "這是第三段。"],
                    "test", 1, str(tmp_path), "zh-CN-YunjianNeural",
                    "+0%", "ffmpeg", max_concurrency=1,
                )

    asyncio.run(run())
    assert len(calls) <= 3
    assert not list(tmp_path.rglob("*.wav"))
