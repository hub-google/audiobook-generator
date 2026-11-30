"""A short verified author note must not stop an entire novel crawl."""
import pytest

from src.artifact_validation import ArtifactValidationError, validate_text


def test_brief_publication_note_is_valid(tmp_path):
    path = tmp_path / "note.txt"
    path.write_text("第71章 上架感言！\n\n今天上架，謝謝支持。", encoding="utf-8")
    assert validate_text(path, clean=False)["characters"] < 30


def test_short_story_chapter_still_fails(tmp_path):
    path = tmp_path / "story.txt"
    path.write_text("第71章 戰鬥\n\n今天上架，謝謝支持。", encoding="utf-8")
    with pytest.raises(ArtifactValidationError, match="too short"):
        validate_text(path, clean=False)


def test_empty_publication_note_still_fails(tmp_path):
    path = tmp_path / "empty.txt"
    path.write_text("第71章 上架感言！\n\n謝謝。", encoding="utf-8")
    with pytest.raises(ArtifactValidationError, match="too short"):
        validate_text(path, clean=False)


def test_short_note_with_access_challenge_still_fails(tmp_path):
    path = tmp_path / "blocked.txt"
    path.write_text("第71章 上架感言！\n\ncaptcha cloudflare", encoding="utf-8")
    with pytest.raises(ArtifactValidationError, match="anti-bot"):
        validate_text(path, clean=False)
