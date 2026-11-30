"""Diagnose public 17Moon DOM reader order without logging chapter prose.

Outputs only paragraph-count / punctuation / reversal metadata for six
previously failing pages. Never echoes source paragraphs or stores text.
"""
from __future__ import annotations

import json
from src.sources.moon17 import Moon17Source
from src.sources.http_client import fetch_page
from src.sources.moon17_reader import _icon_character, _readable_orientation
from bs4.element import NavigableString, Tag

CASES = {
    204: "https://www.17moon.com/book/8Kk/Fv6Gc.html",
    253: "https://www.17moon.com/book/8Kk/Fv7KS.html",
    258: "https://www.17moon.com/book/8Kk/Fv7VE.html",
    323: "https://www.17moon.com/book/8Kk/Fv8oH.html",
    393: "https://www.17moon.com/book/8Kk/FwAH8.html",
    394: "https://www.17moon.com/book/8Kk/FwAKD.html",
}
BAD_START = ("。", "，", "？", "！", "”", "」", "：")
BAD_END = ("“", "「", "（", "(", "，", "、", "：")
GOOD_END = ("。", "！", "？", "！", "”", "」")


def units_of(p):
    units = []
    for child in p.contents:
        if isinstance(child, NavigableString):
            units.extend(str(child))
        elif isinstance(child, Tag):
            if child.name == "i" and any(c.startswith("icon-") for c in child.get("class", ())):
                units.append(_icon_character(child))
            else:
                units.extend(child.get_text("", strip=False))
    return units


def metrics(text):
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    return {"length": len(text), "lines": len(lines),
            "leading_punctuation": sum(x.startswith(BAD_START) for x in lines),
            "trailing_bad": sum(x.endswith(BAD_END) for x in lines),
            "trailing_good": sum(x.endswith(GOOD_END) for x in lines)}


def diagnose(url):
    source = Moon17Source()
    url_now = url
    visited = set()
    reports = []
    while url_now and url_now not in visited and len(visited) < 20:
        visited.add(url_now)
        raw = fetch_page(url_now, source, 30).content
        soup = source.soup(raw)
        article = soup.select_one("article#article")
        if article is None:
            raise RuntimeError("missing article")
        paragraphs = article.select("p")
        rows = []
        for p in paragraphs:
            units = units_of(p)
            raw_text = "".join(units).strip()
            reversed_text = "".join(reversed(units)).strip()
            flagged = "js-reversed-text" in (p.get("class") or [])
            raw_metrics = metrics(raw_text)
            reverse_metrics = metrics(reversed_text)
            chosen = _readable_orientation(units, flagged)
            rows.append({"flagged": flagged, "raw":raw_metrics,
                         "reversed":reverse_metrics, "chosen":metrics(chosen),
                         "chose_alternative":chosen != (reversed_text if flagged else raw_text),
                         "raw_end_bad":raw_text.endswith(("“","「","（","(","，","：")),
                         "reversed_end_bad":reversed_text.endswith(("“","「","（","(","，","："))})
        # Invoke the actual parser for identical navigation and integrity checks.
        _, rendered_body, _, target = source._page(raw, url_now)
        result = {"page":len(reports)+1, "paragraphs":len(rows),
                  "post_render":metrics(rendered_body),
                  "flagged":sum(x["flagged"] for x in rows),
                  "residual":[{"ordinal":i+1,"length":row["chosen"]["length"],
                               "flagged":row["flagged"],
                               "raw_bad":row["raw"]["leading_punctuation"],
                               "reversed_bad":row["reversed"]["leading_punctuation"],
                               "raw_end_good":row["raw"]["trailing_good"],
                               "rev_end_good":row["reversed"]["trailing_good"],
                               "raw_end_bad":row["raw_end_bad"],
                               "rev_end_bad":row["reversed_end_bad"]}
                              for i,row in enumerate(rows) if row["chosen"]["leading_punctuation"]],
                  "flagged_bad_start":sum(x["reversed" if x["flagged"] else "raw"]["leading_punctuation"] for x in rows),
                  "alternate_bad_start":sum(x["raw" if x["flagged"] else "reversed"]["leading_punctuation"] for x in rows),
                  "suspicious_paragraphs":[{"ordinal":i+1,"flagged":row["flagged"],
                                            "raw_bad":row["raw"]["leading_punctuation"],
                                            "reversed_bad":row["reversed"]["leading_punctuation"],
                                            "raw_end_good":row["raw"]["trailing_good"],
                                            "reversed_end_good":row["reversed"]["trailing_good"]}
                                           for i,row in enumerate(rows)
                                           if row["raw"]["leading_punctuation"] or row["reversed"]["leading_punctuation"]]}
        reports.append(result)
        url_now = target
    return reports


def main():
    results = {}
    for number, url in CASES.items():
        try:
            result = diagnose(url)
            results[str(number)] = {"status":"PASS","pages":result}
        except Exception as error:
            results[str(number)] = {"status":"FAIL", "error":str(error)[:200]}
        value = results[str(number)]
        summary = {"chapter":number,"status":value["status"],"error":value.get("error"),
                   "pages":[{"page":p["page"],"original_bad":p["flagged_bad_start"],
                             "alternative_bad":p["alternate_bad_start"],
                             "post_fix_bad":p["post_render"]["leading_punctuation"],
                             "line_count":p["post_render"]["lines"], "residual":p["residual"]}
                            for p in value.get("pages",[])]}
        print(json.dumps(summary,ensure_ascii=False),flush=True)
    with open("moon17-diagnostic.json","w",encoding="utf-8") as output:
        json.dump(results,output,ensure_ascii=False,indent=2)


if __name__ == "__main__":
    main()
