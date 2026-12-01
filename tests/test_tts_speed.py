import asyncio
import inspect
import os
import tempfile
import unittest
from unittest.mock import patch

import yaml

from src.catalog_parser import generate_config_yaml
from src.tts_ms import (
    _generate_one_segment,
    _pause_after,
    _segment_lines_with_paragraphs,
    speech_text_for_voice,
)


class TTSSpeedTests(unittest.TestCase):
    def test_legacy_jobs_keep_original_speed_by_default(self):
        parameters = inspect.signature(_generate_one_segment).parameters
        self.assertEqual(parameters["rate"].default, "+0%")

    def test_generated_config_uses_yunjian_at_one_point_two_five_speed(self):
        parsed = {
            "success": True,
            "book_title": "測試小說",
            "base_url": "https://example.com",
            "chapters": ["/chapter/1"],
            "chapter_titles": ["第一章"],
            "total_chapters": 1,
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = os.path.join(temp_dir, "config.yaml")
            generate_config_yaml(
                "https://example.com/catalog",
                output_path=output_path,
                parsed_result=parsed,
            )
            with open(output_path, encoding="utf-8") as config_file:
                config = yaml.safe_load(config_file)

        self.assertEqual(config["tts"]["edge_voice"], "zh-CN-YunjianNeural")
        self.assertEqual(config["tts"]["edge_rate"], "+25%")

    def test_zh_cn_speech_text_is_simplified_without_changing_display_text(self):
        display = "但在葉秋揮舞著鼠標敲打著鍵盤展開操作的過程中，"
        speech = speech_text_for_voice(display, "zh-CN-YunjianNeural")
        self.assertEqual(display, "但在葉秋揮舞著鼠標敲打著鍵盤展開操作的過程中，")
        self.assertEqual(speech, "但在叶秋挥舞著鼠标，敲打著键盘展开操作的过程中，")

    def test_pause_hierarchy_and_paragraph_boundaries(self):
        lines = ["逗號，\n", "句號。\n", "\n", "下一段。\n"]
        self.assertEqual(
            _segment_lines_with_paragraphs(lines),
            [("逗號，", False), ("句號。", True), ("下一段。", True)],
        )
        self.assertEqual(_pause_after("逗號，"), 130)
        self.assertEqual(_pause_after("冒號："), 210)
        self.assertEqual(_pause_after("句號。"), 340)
        self.assertEqual(_pause_after("句號。", paragraph_end=True), 600)

    def test_edge_tts_receives_configured_rate(self):
        calls = []

        class FakeCommunicate:
            def __init__(self, text, voice, *, rate):
                calls.append((text, voice, rate))

            async def save(self, path):
                with open(path, "wb") as output_file:
                    output_file.write(b"x" * 101)

        with tempfile.TemporaryDirectory() as temp_dir:
            mp3_path = os.path.join(temp_dir, "part.mp3")
            wav_path = os.path.join(temp_dir, "part.wav")
            with patch("src.tts_ms.edge_tts.Communicate", FakeCommunicate):
                result = asyncio.run(
                    _generate_one_segment(
                        asyncio.Semaphore(1),
                        "測試文字",
                        mp3_path,
                        wav_path,
                        "test-part",
                        "zh-CN-YunjianNeural",
                        rate="+25%",
                        max_retries=1,
                    )
                )

        self.assertTrue(result)
        self.assertEqual(calls, [("测试文字", "zh-CN-YunjianNeural", "+25%")])


    def test_tts_never_produces_silent_fallback_even_when_legacy_job_requests_it(self):
        class FailingCommunicate:
            def __init__(self, *args, **kwargs):
                pass

            async def save(self, path):
                raise RuntimeError("simulated provider failure")

        with tempfile.TemporaryDirectory() as temp_dir:
            mp3_path = os.path.join(temp_dir, "failed.mp3")
            wav_path = os.path.join(temp_dir, "failed.wav")
            with patch("src.tts_ms.edge_tts.Communicate", FailingCommunicate):
                with patch("src.tts_ms.create_silent_wav", side_effect=AssertionError(
                        "Missing narration must never be replaced with silence")):
                    result = asyncio.run(_generate_one_segment(
                        asyncio.Semaphore(1), "這段文字必須朗讀",
                        mp3_path, wav_path, "no-silent-fallback",
                        "zh-CN-YunjianNeural",
                        max_retries=1, normalized_retries=0,
                        split_retries=0, silent_fallback=True,
                    ))
            self.assertFalse(result)
            self.assertFalse(os.path.exists(wav_path))

if __name__ == "__main__":
    unittest.main()
