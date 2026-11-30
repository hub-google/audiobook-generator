import os
import re
import math
import yaml
import json
import argparse
import base64
import hashlib
import requests
import unicodedata
from decimal import Decimal
from bs4 import BeautifulSoup
from urllib.parse import urlparse

try:
    from .book_profiles import book_profile_id, validate_remove_patterns
    from .chapter_numbers import normalize_chapter_number_overrides, normalize_positive_chapter_number
except ImportError:
    from book_profiles import book_profile_id, validate_remove_patterns
    from chapter_numbers import normalize_chapter_number_overrides, normalize_positive_chapter_number


MAX_PARALLEL_WORKERS = 17

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.5 Safari/605.1.15",
]


_CHINESE_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "兩": 2, "两": 2,
    "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
    "壹": 1, "貳": 2, "贰": 2, "參": 3, "叁": 3, "肆": 4,
    "伍": 5, "陸": 6, "陆": 6, "柒": 7, "捌": 8, "玖": 9,
}
_CHINESE_UNITS = {
    "十": 10, "拾": 10, "百": 100, "佰": 100, "千": 1000, "仟": 1000,
    "萬": 10000, "万": 10000,
}
_NUMBER_TOKEN = r"[0-9零〇一二兩两三四五六七八九十百千萬万壹貳贰參叁肆伍陸陆柒捌玖拾佰仟]+"
_ORDINAL_UNIT = r"季|卷|部|篇|章|回|節|节|集|話|话"


def normalize_chapter_title(title):
    """Normalize harmless display differences without changing title meaning."""
    normalized = unicodedata.normalize("NFKC", str(title or ""))
    normalized = "".join(
        char for char in normalized
        if unicodedata.category(char) not in {"Cc", "Cf"}
    )
    return re.sub(r"\s+", " ", normalized).strip()


def _chinese_number_to_int(value):
    if not value:
        return None
    if value.isdigit():
        return int(value)
    if any(not char.isdigit() and char not in _CHINESE_DIGITS and char not in _CHINESE_UNITS for char in value):
        return None

    # Tolerate a recurring catalog typo such as `一千七八零二`, which is a
    # shortened/malformed spelling of `一千七百八十二`.  Keep this deliberately
    # narrow so ordinary zeroes in valid Chinese numbers retain their meaning.
    malformed_thousands = re.fullmatch(
        r"([1-9一二兩两三四五六七八九壹貳贰參叁肆伍陸陆柒捌玖])[千仟]"
        r"([1-9一二兩两三四五六七八九壹貳贰參叁肆伍陸陆柒捌玖])"
        r"([1-9一二兩两三四五六七八九壹貳贰參叁肆伍陸陆柒捌玖])"
        r"[零〇0]([1-9一二兩两三四五六七八九壹貳贰參叁肆伍陸陆柒捌玖])",
        value,
    )
    if malformed_thousands:
        digits = [int(char) if char.isdigit() else _CHINESE_DIGITS[char]
                  for char in malformed_thousands.groups()]
        return digits[0] * 1000 + digits[1] * 100 + digits[2] * 10 + digits[3]

    # Strings without units (for example 二〇一) are digit sequences.
    if not any(char in _CHINESE_UNITS for char in value):
        return int("".join(char if char.isdigit() else str(_CHINESE_DIGITS[char]) for char in value))

    total = section = number = 0
    for char in value:
        if char.isdigit():
            number = (number * 10) + int(char)
            continue
        if char in _CHINESE_DIGITS:
            number = (number * 10) + _CHINESE_DIGITS[char]
            continue
        unit = _CHINESE_UNITS[char]
        if unit == 10000:
            section += number
            total += (section or 1) * unit
            section = number = 0
        else:
            section += (number or 1) * unit
            number = 0
    return total + section + number


def _normalize_number_tokens(value):
    """Normalize number tokens in an already isolated chapter identifier."""
    compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", value))

    def replace(match):
        number = _chinese_number_to_int(match.group(0))
        return str(number) if number is not None else match.group(0)

    return re.sub(_NUMBER_TOKEN, replace, compact)


def split_chapter_title(title, normalized_override=None):
    """Split a catalog label into display identifier, normalized identifier and name.

    Only a recognized leading identifier is normalized. Digits in the chapter name
    are deliberately left untouched.
    """
    value = normalize_chapter_title(title)
    override = (
        normalize_positive_chapter_number(normalized_override)
        if normalized_override is not None else None
    )
    spaced_number = rf"(?:{_NUMBER_TOKEN})(?:\s*(?:{_NUMBER_TOKEN}))*"
    first_ordinal = rf"(?:(?:第|地)?\s*{spaced_number}\s*(?:{_ORDINAL_UNIT})\s*)"
    # A following ordinal must explicitly start with `第`. This preserves
    # identifiers such as `第一季第一集`, while preventing a title such as
    # `第141章 一千萬話費` from treating `一千萬話` as another ordinal.
    following_ordinal = rf"(?:第\s*{spaced_number}\s*(?:{_ORDINAL_UNIT})\s*)"
    structural = re.match(
        rf"^(?P<identifier>{first_ordinal}(?:{following_ordinal})*)",
        value,
    )
    special = re.match(
        rf"^(?P<identifier>(?:序章|楔子|番外|後記|后记)\s*(?:第?\s*{spaced_number})?(?:\s*(?:篇|章|回|集))?)",
        value,
    )
    # Some catalogs reverse the ordinary chapter shape and put the unit first,
    # for example `章八十四 借兵` or `章101 新的金主`. Require a separator or
    # the end of the label after the number so a title such as `章一個意外`
    # cannot be misread as chapter 1.
    reversed_chapter = re.match(
        rf"^(?P<identifier>章\s*{spaced_number})(?=\s|[.．、:：\-—]|$)",
        value,
    )
    plain = re.match(
        rf"^(?P<identifier>{spaced_number})(?=\s|[.．、:：\-—])",
        value,
    )
    # A leading 第/地 plus a number is also accepted when the final 章 is
    # missing, but only at a safe boundary so title text is never consumed.
    missing_unit = re.match(
        rf"^(?P<identifier>(?:第|地)\s*{spaced_number})(?=\s|[.．、:：\-—]|$)",
        value,
    )
    # Some source catalogs contain a damaged replacement for the leading `第`
    # (for example `毒695章`).  Recover only the narrow, unambiguous shape of
    # one non-numeric character + number + chapter unit.  Also accept a genuine
    # `第1234標題` whose chapter unit alone was omitted.
    damaged_leading_ordinal = re.match(
        rf"^(?P<identifier>[^\W\d_]\s*{spaced_number}\s*(?:章|回|節|节|集|話|话))(?=\s|[.．、:：\-—]|$)",
        value,
    )
    missing_unit_before_name = re.match(
        rf"^(?P<identifier>第\s*{spaced_number})(?=[^\d\s.．、:：\-—])",
        value,
    )
    match = (
        structural or special or reversed_chapter or missing_unit or plain or
        damaged_leading_ordinal or missing_unit_before_name
    )
    if not match:
        return {
            "display_number": "",
            "normalized_number": override or "",
            "chapter_name": value,
        }

    display_number = match.group("identifier").strip()
    normalized_number = _normalize_number_tokens(display_number)
    normalized_number = normalized_number.replace("后记", "後記").replace("节", "節").replace("话", "話")

    # A single ordinary chapter unit is represented by its number alone. More
    # descriptive identifiers (season/volume/special chapter) retain their labels.
    simple = re.fullmatch(rf"(?:第|地)?({_NUMBER_TOKEN})(?:章|回|節|节|集|話|话)?", re.sub(r"\s+", "", display_number))
    if simple:
        normalized_number = str(_chinese_number_to_int(simple.group(1)))
    elif match is reversed_chapter:
        reversed_number = re.fullmatch(
            rf"章\s*({spaced_number})", display_number,
        )
        normalized_number = str(_chinese_number_to_int(
            re.sub(r"\s+", "", reversed_number.group(1)),
        ))
    elif match is damaged_leading_ordinal:
        damaged_number = re.search(_NUMBER_TOKEN, display_number)
        normalized_number = str(_chinese_number_to_int(damaged_number.group(0)))

    if override is not None:
        normalized_number = override

    chapter_name = value[match.end():].lstrip(" \t-—:：、.．")
    return {
        "display_number": display_number,
        "normalized_number": normalized_number,
        "chapter_name": chapter_name,
    }


def format_output_chapter_title(output_number, source_title):
    """Build a production title from 編號章節數, never from the website number."""
    number = int(output_number)
    if number < 1:
        raise ValueError("編號章節數必須是正整數")
    chapter_name = split_chapter_title(source_title)["chapter_name"].strip()
    return f"第{number}章 {chapter_name}".strip()


def normalize_chapter_name_for_comparison(name):
    """Remove all display whitespace from a chapter name for duplicate matching."""
    return re.sub(r"\s+", "", normalize_chapter_title(name))


def parse_chapter_number(title):
    """Return a leading chapter number, supporting Arabic and Chinese forms."""
    normalized = split_chapter_title(title)["normalized_number"]
    return int(normalized) if normalized.isdigit() else None


def analyze_duplicate_chapters(
    chapter_titles, chapter_urls=None, use_normalized_number=True, use_chapter_name=True,
    normalized_number_overrides=None, use_number_and_name=False,
):
    """Mark later entries matching any enabled, non-empty duplicate condition."""
    urls = list(chapter_urls or [])
    seen_numbers = {}
    seen_names = {}
    seen_number_and_names = {}
    duplicate_indices = []
    duplicates = []
    chapter_numbers = []

    for index, raw_title in enumerate(chapter_titles, 1):
        parts = split_chapter_title(raw_title, (normalized_number_overrides or {}).get(str(index)))
        normalized_number = parts["normalized_number"]
        if normalized_number.isdigit():
            number = int(normalized_number)
        else:
            try:
                number = normalized_number if Decimal(normalized_number) > 0 else None
            except (ValueError, ArithmeticError):
                number = None
        chapter_numbers.append(number)
        normalized_name = normalize_chapter_name_for_comparison(parts["chapter_name"])
        reasons = []
        original_indices = set()
        if use_normalized_number and normalized_number and normalized_number in seen_numbers:
            reasons.append("normalized_chapter_number")
            original_indices.add(seen_numbers[normalized_number])
        if use_chapter_name and normalized_name and normalized_name in seen_names:
            reasons.append("chapter_name_without_whitespace")
            original_indices.add(seen_names[normalized_name])
        pair = (normalized_number, normalized_name)
        if (use_number_and_name and normalized_number and normalized_name and
                pair in seen_number_and_names):
            reasons.append("normalized_chapter_number_and_name_without_whitespace")
            original_indices.add(seen_number_and_names[pair])

        if original_indices:
            duplicate_indices.append(index)
            duplicates.append({
                "index": index,
                "title": str(raw_title or "").strip(),
                "url": urls[index - 1] if index <= len(urls) else "",
                "chapter_number": number,
                "normalized_chapter_number": normalized_number,
                "chapter_name": parts["chapter_name"],
                "reasons": list(reasons),
                "original_indices": sorted(original_indices),
            })
        if use_normalized_number and normalized_number:
            seen_numbers.setdefault(normalized_number, index)
        if use_chapter_name and normalized_name:
            seen_names.setdefault(normalized_name, index)
        if use_number_and_name and normalized_number and normalized_name:
            seen_number_and_names.setdefault(pair, index)

    return {
        "chapter_numbers": chapter_numbers,
        "duplicate_indices": duplicate_indices,
        "duplicate_chapters": duplicates,
        "duplicate_chapter_count": len(duplicate_indices),
    }


def find_direct_duplicate_matches(
    chapter_titles, index, use_normalized_number=True, use_chapter_name=True,
    normalized_number_overrides=None, use_number_and_name=False,
):
    """Return only entries that directly match the selected chapter.

    Unlike the GUI's former graph traversal, this deliberately does not follow
    matches through a third chapter. Each returned reason therefore describes
    a comparison between ``index`` and that exact entry.
    """
    titles = list(chapter_titles or [])
    selected_index = int(index)
    if not 1 <= selected_index <= len(titles):
        return []

    overrides = normalized_number_overrides or {}
    selected = split_chapter_title(
        titles[selected_index - 1], overrides.get(str(selected_index)),
    )
    selected_number = selected["normalized_number"]
    selected_name = normalize_chapter_name_for_comparison(selected["chapter_name"])
    matches = []

    for other_index, raw_title in enumerate(titles, 1):
        if other_index == selected_index:
            continue
        other = split_chapter_title(raw_title, overrides.get(str(other_index)))
        other_number = other["normalized_number"]
        other_name = normalize_chapter_name_for_comparison(other["chapter_name"])
        reasons = []
        if (use_normalized_number and selected_number and
                selected_number == other_number):
            reasons.append("normalized_chapter_number")
        if use_chapter_name and selected_name and selected_name == other_name:
            reasons.append("chapter_name_without_whitespace")
        if (use_number_and_name and selected_number and selected_name and
                selected_number == other_number and selected_name == other_name):
            reasons.append("normalized_chapter_number_and_name_without_whitespace")
        if reasons:
            matches.append({"index": other_index, "reasons": reasons})

    return matches


def normalize_number_overrides(overrides=None):
    """Validate stable catalog UUID -> positive normalized chapter number."""
    return normalize_chapter_number_overrides(overrides)


def apply_chapter_title_overrides(parsed_result, overrides=None, normalized_number_overrides=None):
    """Apply immutable catalog UUID title and normalized-number overrides."""
    if not isinstance(parsed_result, dict):
        return parsed_result
    titles = list(parsed_result.get("chapter_titles") or [])
    accepted = {}
    for raw_index, title in (overrides or {}).items():
        try:
            index = int(raw_index)
        except (TypeError, ValueError):
            continue
        if 1 <= index <= len(titles) and str(title or "").strip():
            titles[index - 1] = normalize_chapter_title(title)
            accepted[str(index)] = titles[index - 1]
    parsed_result["chapter_titles"] = titles
    parsed_result["chapter_title_overrides"] = accepted
    normalized = {
        key: value for key, value in normalize_number_overrides(normalized_number_overrides).items()
        if int(key) <= len(titles)
    }
    parsed_result["chapter_normalized_number_overrides"] = normalized
    analysis = analyze_duplicate_chapters(
        titles, parsed_result.get("chapters") or [],
        normalized_number_overrides=normalized,
    )
    for key, value in analysis.items():
        parsed_result[key] = value
    return parsed_result


def decode_chapter_title_overrides(value):
    if not value:
        return {}
    try:
        decoded = base64.b64decode(str(value), validate=True).decode("utf-8")
        data = json.loads(decoded)
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("章節名稱修改資料格式無效") from error
    if not isinstance(data, dict):
        raise ValueError("章節名稱修改資料必須是物件")
    return {str(key): str(title) for key, title in data.items() if str(title).strip()}


def effective_chapter_parts(parsed_result, source_uuid):
    index = int(source_uuid)
    title = (parsed_result.get("chapter_titles") or [])[index - 1]
    override = (parsed_result.get("chapter_normalized_number_overrides") or {}).get(str(index))
    return split_chapter_title(title, override)


def effective_chapter_title(parsed_result, source_uuid):
    """Return the production title, using an edited normalized number as 第N章."""
    parts = effective_chapter_parts(parsed_result, source_uuid)
    if str(source_uuid) not in (parsed_result.get("chapter_normalized_number_overrides") or {}):
        return (parsed_result.get("chapter_titles") or [])[int(source_uuid) - 1]
    return " ".join(value for value in (
        f"第{parts['normalized_number']}章", parts["chapter_name"],
    ) if value).strip()

def catalog_identity(result):
    # Titles/URLs/order are all relevant to a user's selection and overrides.
    data = {'chapters': result['chapters'], 'titles': result.get('chapter_titles') or []}
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


def adopt_latest_catalog_identity(result, snapshot):
    """Keep book settings, but make the freshly fetched catalog authoritative."""
    actual = catalog_identity(result)
    previous = snapshot.get("catalog_identity")
    if previous and previous != actual:
        print(
            "[CatalogParser] 警告：來源目錄已變更；"
            f"改用最新目錄（舊 {previous}，新 {actual}）"
        )
    snapshot["catalog_identity"] = actual
    return actual


def parse_catalog(catalog_url, html=None):
    try:
        from .sources import resolve_source
        from .sources.http_client import fetch_page
    except ImportError:
        from sources import resolve_source
        from sources.http_client import fetch_page
    source = resolve_source(catalog_url)
    target_url = getattr(source, 'catalog_url', lambda u: u)(catalog_url)
    if html is None:
        result = source.load_catalog(target_url, lambda url: fetch_page(url, source).content)
    else:
        result = source.parse_catalog(html, target_url)
    result['source_max_parallel'] = max(1, min(17, int(getattr(source, 'max_parallel', 17))))
    result['needs_browser_scrape'] = bool(getattr(source, 'requires_browser', False))
    result['book_title'] = re.sub(r'[\\/:*?"<>|]', '', result['book_title'])
    result['catalog_identity'] = catalog_identity(result)
    result.update(analyze_duplicate_chapters(result['chapter_titles'], result['chapters']))
    return result


def fetch_69shuba_full_novels(url="https://69shuba.com/novels/full"):
    try:
        from .sources.shuba69 import fetch_69shuba_full_novels as _fetch
    except ImportError:
        from sources.shuba69 import fetch_69shuba_full_novels as _fetch
    return _fetch(url)


def generate_config_yaml(catalog_url, start_chap=1, end_chap=10, output_path="config.yaml",
                          exclude_chapters=None, chapters_per_worker=5,
                          parsed_result=None, renumber_selected=False, book_profile_snapshot=None,
                          chapter_order=None):
    """
    根據解析結果生成 config.yaml 檔案。
    parsed_result: 可傳入已爬取的 parse_catalog() 結果，避免重複爬取。
    """
    if exclude_chapters is None:
        exclude_chapters = []

    res = parsed_result if parsed_result is not None else parse_catalog(catalog_url)
    if not res["success"] or res["total_chapters"] == 0:
        raise ValueError("無法解析章節或章節清單為空！")

    total = res["total_chapters"]
    start_chap = max(1, start_chap)
    end_chap   = min(total, end_chap)

    if start_chap > total:
        raise ValueError(f"開始章節({start_chap})超出全書總章節數({total})！")
    if start_chap > end_chap:
        raise ValueError(f"開始章節({start_chap})大於結束章節({end_chap})！")

    # chapter_order stores stable 1-based catalog UUIDs.  It is the production
    # order selected in the GUI; UUIDs only locate source URLs.
    requested_order = [int(value) for value in (chapter_order or [])]
    valid_order = []
    seen = set()
    for source_index in requested_order:
        if start_chap <= source_index <= end_chap and source_index not in seen:
            valid_order.append(source_index)
            seen.add(source_index)
    for source_index in range(start_chap, end_chap + 1):
        if source_index not in seen:
            valid_order.append(source_index)

    # 包含標題與 URL，依實際製作順序過濾排除的章節
    selected_chapters = []
    source_indices = []
    selected_titles = []
    for source_index in valid_order:
        if source_index not in exclude_chapters:
            selected_chapters.append(res["chapters"][source_index - 1])
            source_indices.append(source_index)
            selected_titles.append(effective_chapter_title(res, source_index))

    # selected_indices is the output numbering used by RawText and every later
    # pipeline stage. source_indices remains tied to the origin catalog.
    selected_indices = (
        list(range(1, len(selected_chapters) + 1))
        if renumber_selected or requested_order else list(source_indices)
    )

    snapshot = dict(book_profile_snapshot or {})
    try:
        from .source_identity import source_fingerprint
    except ImportError:
        from source_identity import source_fingerprint
    fingerprint = source_fingerprint(catalog_url)
    if snapshot.get('catalog_url') and source_fingerprint(snapshot['catalog_url']) != fingerprint:
        raise ValueError('Book profile belongs to a different source URL')
    cleaner_patterns = validate_remove_patterns(snapshot.get("cleaner_remove_patterns") or [])
    config_data = {
        "source_schema_version": 1,
        "needs_browser_scrape": bool(res.get("needs_browser_scrape", False)),
        # Carry the adapter's site capacity through to GitHub's scrape matrix.
        # Previously dropped: all scrape jobs silently fell back to 17 runners.
        "source_max_parallel": int(res.get("source_max_parallel", 17)),
        "source_fingerprint": fingerprint,
        "source_id": res.get("source_id", ""),
        "parser_version": res.get("parser_version", ""),
        "source_book_id": res.get("source_book_id", ""),
        "chapter_records": [res["chapter_records"][i-1] for i in source_indices] if res.get("chapter_records") else [],
        "catalog_snapshot": res,
        "book_title": res["book_title"],
        "base_url": res["base_url"],
        "catalog_url": catalog_url,
        "start_chapter": start_chap,
        "end_chapter": end_chap,
        "total_available_chapters": total,
        "chapters": selected_chapters,
        "source_indices": source_indices,
        "selected_indices": selected_indices,
        "chapter_titles": selected_titles,
        # All production stages use 編號章節數. Website numbering remains
        # catalog metadata only and must never become the video/YT chapter number.
        "chapter_title_by_index": {
            str(output_index): format_output_chapter_title(output_index, title)
            for output_index, title in zip(selected_indices, selected_titles)
        },
        "renumber_selected": bool(renumber_selected),
        "chapter_order": source_indices,
        "chapters_per_worker": chapters_per_worker,  # 新增：讓 Worker 知道每台機器的額度
        "book_profile_id": book_profile_id(catalog_url),
        "profile_revision": int(snapshot.get("profile_revision") or 0),
        "manual_cover": dict(snapshot.get("manual_cover") or {}),
        "cleaner": {
            "remove_patterns": cleaner_patterns,
            "fingerprint": str(snapshot.get("cleaner_fingerprint") or "") or hashlib.sha256(
                ("cleaner-v4-prosody|" + json.dumps(cleaner_patterns, ensure_ascii=False, separators=(",", ":"))).encode("utf-8")
            ).hexdigest(),
        },
        "tts": {
            "engine": "edge-tts",
            "edge_voice": "zh-CN-YunjianNeural",
            "edge_rate": "+25%"
        },
        "paths": {
            "workspace_base": "Workspace"
        },
        "gdrive_folder_id": os.environ.get("GDRIVE_FOLDER_ID", "")
    }

    with open(output_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(config_data, f, allow_unicode=True, sort_keys=False)

    print(f"[CatalogParser] 成功生成 {output_path}：書名【{res['book_title']}】，選取範圍 {start_chap} 至 {end_chap} 章（實際處理 {len(selected_chapters)} 章，全書 {total} 章）")
    return config_data


def generate_matrix(catalog_url, start_chap=1, end_chap=10, chapters_per_worker=5,
                    exclude_chapters=None, parsed_result=None, renumber_selected=False,
                    chapter_order=None):
    """
    解析目錄並計算每台 GitHub Actions worker 負責的章節子集。
    回傳符合 GitHub Actions matrix 格式的 dict：
      { "include": [ {"worker_id": 0}, ... ] }
    同時也回傳 (matrix, book_title, effective_chapters_per_worker)。
    parsed_result: 可傳入已爬取的 parse_catalog() 結果，避免重複爬取。
    """
    if exclude_chapters is None:
        exclude_chapters = []

    res = parsed_result if parsed_result is not None else parse_catalog(catalog_url)
    if not res["success"] or res["total_chapters"] == 0:
        raise ValueError("無法解析章節或章節清單為空！")

    total = res["total_chapters"]
    start_chap = max(1, start_chap)
    end_chap   = min(total, end_chap)

    if start_chap > total:
        raise ValueError(f"開始章節({start_chap})超出全書總章節數({total})！")
    if start_chap > end_chap:
        raise ValueError(f"開始章節({start_chap})大於結束章節({end_chap})！")

    requested_order = [int(value) for value in (chapter_order or [])]
    valid_order = []
    seen = set()
    for source_index in requested_order:
        if start_chap <= source_index <= end_chap and source_index not in seen:
            valid_order.append(source_index)
            seen.add(source_index)
    for source_index in range(start_chap, end_chap + 1):
        if source_index not in seen:
            valid_order.append(source_index)

    # 建立過濾後的章節列表；global_idx 就是實際「編號章節數」。
    selected_with_idx = []
    for source_index in valid_order:
        if source_index not in exclude_chapters:
            output_idx = len(selected_with_idx) + 1 if renumber_selected or requested_order else source_index
            selected_with_idx.append({
                "url": res["chapters"][source_index - 1], "source_idx": source_index,
                "global_idx": output_idx,
            })

    if not selected_with_idx:
        raise ValueError(f"設定範圍內沒有任何可處理的章節（可能全部被排除）！")

    # Matrix 的總 worker 數必須與 workflow 的 max-parallel 一致，避免多出的
    # worker 排隊，等前一批完成後才啟動。
    total_selected = len(selected_with_idx)
    if total_selected > 0:
        required_workers = math.ceil(total_selected / chapters_per_worker)
        if required_workers > MAX_PARALLEL_WORKERS:
            chapters_per_worker = math.ceil(total_selected / MAX_PARALLEL_WORKERS)
            print(
                f"[CatalogParser] 提示：章節數較多，自動調整每台機器處理章節數為 "
                f"{chapters_per_worker} 章 (總共最多 {MAX_PARALLEL_WORKERS} 台，0 排隊)"
            )

    includes = []
    for i in range(0, len(selected_with_idx), chapters_per_worker):
        chunk = selected_with_idx[i:i + chapters_per_worker]
        start_c = chunk[0]["global_idx"]
        end_c = chunk[-1]["global_idx"]
        includes.append({
            "worker_id": len(includes),
            "book_title": res["book_title"],
            "start_chap": start_c,
            "end_chap": end_c
        })

    matrix = {"include": includes}
    print(f"[CatalogParser] Matrix: {len(includes)} workers，每台最多 {chapters_per_worker} 章，共 {total_selected} 章待處理")
    # 回傳 effective chapters_per_worker 以便呼叫端同步更新 config.yaml
    return matrix, res["book_title"], chapters_per_worker


def generate_matrix_from_config(config):
    selected_indices = [int(x) for x in config.get("selected_indices") or []]
    if not selected_indices:
        raise ValueError("config has no selected_indices")
    book_title = str(config.get("book_title") or "有聲小說全集")
    cpw = int(config.get("chapters_per_worker") or 10)
    if cpw <= 0:
        cpw = 10
    total_selected = len(selected_indices)
    if math.ceil(total_selected / cpw) > MAX_PARALLEL_WORKERS:
        cpw = math.ceil(total_selected / MAX_PARALLEL_WORKERS)
    includes = []
    for i in range(0, total_selected, cpw):
        chunk = selected_indices[i:i + cpw]
        includes.append({
            "worker_id": len(includes),
            "book_title": book_title,
            "start_chap": chunk[0],
            "end_chap": chunk[-1],
        })
    matrix = {"include": includes}
    print(f"[CatalogParser] Restored Matrix: {len(includes)} workers, max {cpw} chapters/worker, total {total_selected} chapters")
    return matrix, book_title, cpw


def validate_and_restore_config(config_path, output_config_path=None, output_matrix_path=None):
    if not os.path.isfile(config_path):
        raise FileNotFoundError(f"Config file not found: {config_path}")
    with open(config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}

    book_title = config.get("book_title")
    if not book_title or not str(book_title).strip():
        raise RuntimeError("Strict resume validation failed: config.yaml is missing book_title")

    book_profile_id = config.get("book_profile_id")
    if not book_profile_id or not str(book_profile_id).strip():
        raise RuntimeError("Strict resume validation failed: config.yaml is missing book_profile_id")

    if "profile_revision" not in config or config["profile_revision"] is None:
        raise RuntimeError("Strict resume validation failed: config.yaml is missing profile_revision")

    cleaner = config.get("cleaner")
    if not isinstance(cleaner, dict):
        raise RuntimeError("Strict resume validation failed: config.yaml is missing cleaner configuration")
    if not isinstance(cleaner.get("remove_patterns"), list):
        raise RuntimeError("Strict resume validation failed: cleaner.remove_patterns must be a list")
    cleaner_fp = cleaner.get("fingerprint")
    if not cleaner_fp or not str(cleaner_fp).strip():
        raise RuntimeError("Strict resume validation failed: cleaner.fingerprint is missing or empty")

    if "manual_cover" not in config or not isinstance(config.get("manual_cover"), dict):
        raise RuntimeError("Strict resume validation failed: config.yaml is missing manual_cover configuration")

    selected_indices = config.get("selected_indices")
    if not selected_indices or not isinstance(selected_indices, list):
        raise RuntimeError("Strict resume validation failed: config.yaml is missing selected_indices")

    source_indices = config.get("source_indices")
    if not source_indices or not isinstance(source_indices, list) or len(source_indices) != len(selected_indices):
        raise RuntimeError("Strict resume validation failed: config.yaml source_indices does not match selected_indices")

    chapters = config.get("chapters")
    if not chapters or not isinstance(chapters, list) or len(chapters) != len(selected_indices):
        raise RuntimeError("Strict resume validation failed: config.yaml chapters does not match selected_indices")

    if "chapter_order" not in config or not isinstance(config.get("chapter_order"), list):
        raise RuntimeError("Strict resume validation failed: config.yaml is missing chapter_order")

    if output_config_path and os.path.abspath(config_path) != os.path.abspath(output_config_path):
        import shutil
        os.makedirs(os.path.dirname(os.path.abspath(output_config_path)), exist_ok=True)
        shutil.copy2(config_path, output_config_path)

    if output_matrix_path:
        matrix, _, _ = generate_matrix_from_config(config)
        os.makedirs(os.path.dirname(os.path.abspath(output_matrix_path)), exist_ok=True)
        with open(output_matrix_path, "w", encoding="utf-8") as f:
            json.dump(matrix, f, ensure_ascii=False)
        print(f"[CatalogParser] Restored Matrix JSON written to {output_matrix_path} ({len(matrix['include'])} workers)")

    return config


if __name__ == "__main__":
    # 範例網址格式: https://tw.hjwzw.com/Book/Chapter/1644
    parser = argparse.ArgumentParser(description="Parse novel catalog and generate config.yaml + matrix.json")
    parser.add_argument("--restore-config",  type=str, default="", help="Path to existing config.yaml to validate and restore for resume")
    parser.add_argument("--url",            type=str, default="", help="Catalog URL (e.g. https://tw.hjwzw.com/Book/Chapter/1644)")
    parser.add_argument("--start",          type=int, default=1,  help="Start chapter index (1-based)")
    parser.add_argument("--end",            type=int, default=10, help="End chapter index (1-based)")
    parser.add_argument("--output",         type=str, default="config.yaml", help="Output YAML config path")
    parser.add_argument("--workers",        type=int, default=0,  help="Chapters per worker (0 = single job mode)")
    parser.add_argument("--matrix-output",  type=str, default="", help="Path to write matrix JSON (for GitHub Actions)")
    parser.add_argument("--exclude-chapters", type=str, default="", help="Comma separated 1-based indices to exclude")
    parser.add_argument("--renumber-selected", type=str, default="false", help="Renumber selected chapters consecutively")
    parser.add_argument("--chapter-title-overrides-b64", type=str, default="", help="Base64 JSON mapping stable catalog UUIDs to edited full titles")
    parser.add_argument("--chapter-order-b64", type=str, default="", help="Base64 JSON array of stable catalog UUIDs in production order")
    parser.add_argument("--book-profile-snapshot-b64", type=str, default="", help="Base64 JSON immutable per-book settings snapshot")
    args = parser.parse_args()

    if args.restore_config:
        validate_and_restore_config(args.restore_config, args.output, args.matrix_output)
        raise SystemExit(0)

    if not args.url:
        parser.error("the following arguments are required: --url (or provide --restore-config)")

    exclude_list = []
    if args.exclude_chapters:
        try:
            exclude_list = [int(x.strip()) for x in args.exclude_chapters.split(",") if x.strip()]
        except ValueError:
            pass

    chapters_per_worker_input = args.workers if args.workers > 0 else 10
    renumber_selected = args.renumber_selected.strip().lower() in {"1", "true", "yes", "on"}
    chapter_order = []
    if args.chapter_order_b64:
        try:
            chapter_order = json.loads(base64.b64decode(args.chapter_order_b64).decode("utf-8"))
            if not isinstance(chapter_order, list):
                raise ValueError("章節順序必須是 JSON 陣列")
            chapter_order = [int(value) for value in chapter_order]
        except Exception as error:
            raise ValueError(f"無法解碼實際章節順序：{error}") from error

    # ── 只爬取一次目錄，共用於 config 與 matrix ──
    print(f"[CatalogParser] 正在解析目錄：{args.url}")
    snapshot = {}
    if args.book_profile_snapshot_b64:
        try:
            snapshot = json.loads(base64.b64decode(args.book_profile_snapshot_b64).decode("utf-8"))
        except Exception as error:
            raise ValueError(f"無法解碼書籍設定快照：{error}") from error
        if not isinstance(snapshot, dict):
            raise ValueError("書籍設定快照必須是 JSON 物件")
        validate_remove_patterns(snapshot.get("cleaner_remove_patterns") or [])
    parsed = parse_catalog(args.url)
    adopt_latest_catalog_identity(parsed, snapshot)
    overrides = snapshot.get("chapter_title_overrides") or decode_chapter_title_overrides(args.chapter_title_overrides_b64)
    apply_chapter_title_overrides(
        parsed, overrides, snapshot.get("chapter_normalized_number_overrides") or {},
    )

    # ── 若需要 matrix，先計算以取得可能自動調整後的 chapters_per_worker ──
    effective_cpw = chapters_per_worker_input
    if args.workers > 0 and args.matrix_output:
        matrix, _, effective_cpw = generate_matrix(
            args.url, args.start, args.end,
            chapters_per_worker_input,
            exclude_chapters=exclude_list,
            parsed_result=parsed,
            renumber_selected=renumber_selected,
            chapter_order=chapter_order,
        )
        with open(args.matrix_output, "w", encoding="utf-8") as f:
            json.dump(matrix, f, ensure_ascii=False)
        print(f"[CatalogParser] Matrix JSON 已寫入 {args.matrix_output} ({len(matrix['include'])} workers)")

    # ── 生成 config.yaml，使用調整後的 effective_cpw 確保兩者一致 ──
    generate_config_yaml(
        args.url, args.start, args.end, args.output,
        exclude_chapters=exclude_list,
        chapters_per_worker=effective_cpw,
        parsed_result=parsed,
        renumber_selected=renumber_selected,
        book_profile_snapshot=snapshot,
        chapter_order=chapter_order,
    )
