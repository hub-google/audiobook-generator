import re
from urllib.parse import urlsplit
from .base import SourceAdapter, Chapter, SourceParseError


class HJWZWSource(SourceAdapter):
    source_id = "hjwzw"
    # Known public catalog used by the source's live/full-book regression tests.
    test_book_url = "https://tw.hjwzw.com/Book/1889"
    version = "2"
    hosts = ("tw.hjwzw.com", "www.hjwzw.com", "hjwzw.com")
    opening_labels = ("黃金屋", "黄金屋")

    def book_id(self, url):
        match = re.search(r"/Book/(?:Chapter/|Read/)?(\d+)", urlsplit(url).path, re.I)
        if not match:
            raise SourceParseError("無效的黃金屋書籍網址")
        return match[1]

    def catalog_url(self, url):
        query = f'?{urlsplit(url).query}' if urlsplit(url).query else ''
        return self.absolute_url(url, f"/Book/Chapter/{self.book_id(url)}{query}")

    def metadata_url(self, url):
        return self.absolute_url(url, f"/Book/{self.book_id(url)}")

    def parse_catalog(self, html, url):
        soup = self.soup(html)
        title = soup.find("h1")
        metadata = self.parse_metadata(html, url)
        title = title.get_text(strip=True) if title else metadata['title']
        if not title and soup.title:
            title = soup.title.get_text().split('-')[0].split('_')[0].strip()
        chapters = []
        for a in soup.find_all('a', href=True):
            if '/book/read/' not in a['href'].lower() and '/read/' not in a['href'].lower():
                continue
            href = self.absolute_url(url, a['href'])
            label = a.get_text(strip=True)
            chapters.append(Chapter(urlsplit(href).path + ('?' + urlsplit(href).query if urlsplit(href).query else ''), href, label, label, len(chapters)+1))
        # Some catalogs append a previously omitted chapter at the end.
        # Sort only when labels prove an unambiguous complete 1..N sequence;
        # preserve site order for volumes, prologues, extras and duplicate labels.
        try:
            from ..catalog_parser import parse_chapter_number
        except ImportError:
            from catalog_parser import parse_chapter_number
        numbers = [parse_chapter_number(ch.title) for ch in chapters]
        if numbers and None not in numbers and set(numbers) == set(range(1, len(chapters) + 1)):
            chapters = [ch for _, ch in sorted(zip(numbers, chapters), key=lambda pair: pair[0])]
            for index, chapter in enumerate(chapters, 1):
                chapter.source_order = index
        return self.catalog_result(url, title, chapters)

    def parse_chapter(self, html, url):
        soup = self.soup(html)
        title = soup.find('h1')
        body = soup.find('div', style=lambda v: v and 'word-wrap: break-word' in v and 'text-indent: 2em' in v)
        if not title or not body or not body.get_text(strip=True):
            raise SourceParseError('黃金屋章節結構不符或正文空白')
        for node in body.select('script, style, iframe'):
            node.decompose()
        return title.get_text(strip=True), body.get_text(separator='\n', strip=True)
