"""17Moon's public HTML may contain contradictory paragraph reversal flags.

Correct only clearly inverted prose; keep all other integrity checks.
"""
from bs4 import BeautifulSoup

from src.sources.moon17_reader import _readable_orientation, render_article
from src.sources.moon17 import Moon17Source


def test_mislabeled_reversed_paragraph_stays_normal():
    sentence = "今天我們一起努力完成這件非常重要的事情。"
    soup = BeautifulSoup(f'<article id="article"><p class="js-reversed-text">{sentence}</p></article>', "html.parser")
    render_article(soup.article)
    assert soup.p.get_text() == sentence


def test_unmarked_reversed_paragraph_is_reconstructed():
    sentence = "今天我們一起努力完成這件非常重要的事情。"
    soup = BeautifulSoup(f'<article id="article"><p>{"".join(reversed(sentence))}</p></article>', "html.parser")
    render_article(soup.article)
    assert soup.p.get_text() == sentence


def test_correctly_flagged_reversed_paragraph_is_preserved():
    sentence = "今天我們一起努力完成這件非常重要的事情。"
    soup = BeautifulSoup(f'<article id="article"><p class="js-reversed-text">{"".join(reversed(sentence))}</p></article>', "html.parser")
    render_article(soup.article)
    assert soup.p.get_text() == sentence


def test_ambiguous_sentence_is_not_auto_changed():
    text = "無法確定方向的短文"
    assert _readable_orientation(list(text), False) == text
    assert _readable_orientation(list(text), True) == text[::-1]


def test_parser_still_rejects_multiple_corrupt_paragraphs():
    from src.sources.base import SourceParseError
    import pytest
    source = Moon17Source()
    with pytest.raises(SourceParseError, match="文字順序異常"):
        source._check_text("。錯誤順序\n。錯誤順序\n。錯誤順序")


def test_short_mislabeled_dialogue_uses_punctuation_evidence():
    source = "大家都平安。"
    soup = BeautifulSoup(
        f'<article><p class="js-reversed-text">{source}</p><p>{"".join(reversed(source))}</p></article>',
        "html.parser",
    )
    render_article(soup.article)
    assert [node.get_text() for node in soup.select("p")] == [source, source]


def test_ambiguous_both_end_punctuation_is_not_guessed():
    text = "。確實如此。"
    assert _readable_orientation(list(text), False) == text
    assert _readable_orientation(list(text), True) == text[::-1]
