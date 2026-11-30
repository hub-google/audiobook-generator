"""Keep the nine independent source parsers and live/full tests on the same URLs.

This is an offline contract test: it must never fetch or retain novel text.
"""
import inspect

from src.sources import resolve_source
from src.sources.registry import SOURCES
from src.sources.shuba69 import fetch_69shuba_full_novels
from tools.validate_full_novel_sources import NOVELS
from tools.validate_sources_live import SAMPLES


def test_all_source_python_modules_own_a_valid_public_test_catalog():
    assert len(SOURCES) == 9
    assert set(SOURCES) == set(NOVELS) == set(SAMPLES)
    assert len({adapter.test_book_url for adapter in SOURCES.values()}) == 9
    for source_id, adapter in SOURCES.items():
        url = adapter.test_book_url
        assert url.startswith("https://")
        assert adapter.matches(url), (source_id, url)
        assert resolve_source(url, source_id) is adapter
        assert adapter.book_id(adapter.catalog_url(url)) == adapter.book_id(url)
        assert NOVELS[source_id] == SAMPLES[source_id] == url


def test_shuba_full_novels_helper_uses_the_verified_bare_host():
    default = inspect.signature(fetch_69shuba_full_novels).parameters["url"].default
    assert default == "https://69shuba.com/novels/full"
