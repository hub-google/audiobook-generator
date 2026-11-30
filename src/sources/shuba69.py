import re
from urllib.parse import urlsplit, urlunsplit
from .base import SourceAdapter, Chapter, SourceParseError


class Shuba69Source(SourceAdapter):
    source_id = "shuba69"
    # Known public catalog used by the source's live/full-book regression tests.
    test_book_url = "https://69shuba.com/book/88746/"
    version = "4"
    plain_http = True
    user_agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    hosts = ("www.69shuba.com", "69shuba.com")
    encoding = "gb18030"
    # Whole-book verification hit HTTP 429 after about 30 rapid requests.
    # Keep one worker and use a source-wide conservative pace, not 17 runners.
    max_parallel = 1
    min_interval = 3.5
    worker_start_jitter = (0.5, 1.5)

    def load_chapter(self, url, fetch):
        """Read older saved www chapter URLs from the canonical bare host.

        Previous GitHub workflow snapshots persisted www.69shuba.com URLs,
        while new catalog results already prefer 69shuba.com. Preserve the
        chapter path, identifier and query; do not change stored queue identity.
        """
        parts = urlsplit(url)
        if parts.hostname == "www.69shuba.com":
            url = urlunsplit((parts.scheme, "69shuba.com", parts.path,
                             parts.query, parts.fragment))
        return super().load_chapter(url, fetch)

    def book_id(self, url):
        match = re.search(r'/(?:book|txt)/(\d+)', urlsplit(url).path, re.I)
        if not match:
            raise SourceParseError('無效的 69 書吧書籍網址')
        return match[1]

    def get_referer(self, url):
        try:
            bid = self.book_id(url)
            return self.absolute_url(url, f'https://69shuba.com/book/{bid}/')
        except Exception:
            return "https://69shuba.com/"

    def catalog_url(self, url):
        query = f'?{urlsplit(url).query}' if urlsplit(url).query else ''
        return self.absolute_url(url, f'https://69shuba.com/book/{self.book_id(url)}/{query}')

    def metadata_url(self, url):
        return self.absolute_url(url, f'https://69shuba.com/book/{self.book_id(url)}.htm')

    def clean_title(self, title):
        return re.sub(r'^\s*\d+\s*[.．]\s*', '', title).strip()

    def parse_metadata(self, html, url):
        result = super().parse_metadata(html, url)
        body = self.soup(html).select_one('.navtxt')
        if body:
            result['description'] = body.get_text('\n', strip=True)
        return result

    def parse_catalog(self, html, url):
        soup = self.soup(html)
        root = soup.select_one('#catalog')
        if root is None:
            raise SourceParseError('69 書吧目錄容器不存在')
        heading = root.find('h1') or soup.find('h1')
        title = re.sub(r'(最新章[節节]|章[節节]列表).*$', '', heading.get_text(strip=True)) if heading else ''
        entries = []
        seen = set()
        book_id = self.book_id(url)
        for a in root.select('a[href]'):
            original = self.absolute_url(url, a['href'])
            parts = urlsplit(original)
            match = re.fullmatch(r'/txt/' + re.escape(book_id) + r'/(\d+)/?', parts.path)
            if match and match[1] not in seen:
                label = a.get_text(strip=True)
                if not label:
                    raise SourceParseError('69 書吧章節標題空白')
                seen.add(match[1])
                # The published bare domain is reachable using ordinary HTTP.
                # Never inherit a blocked www hostname from an absolute href.
                target = self.absolute_url(url, urlunsplit(("https","69shuba.com",parts.path,parts.query,parts.fragment)))
                entries.append((match[1], target, label))
        # DOM may be descending. IDs are site publication IDs, not title numbers.
        if len(entries) > 1 and int(entries[0][0]) > int(entries[-1][0]):
            entries.reverse()
        chapters = [Chapter(cid, href, label, self.clean_title(label), i)
                    for i, (cid, href, label) in enumerate(entries, 1)]
        return self.catalog_result(url, title, chapters, metadata=self.parse_metadata(html, url))

    def parse_chapter(self, html, url):
        soup = self.soup(html)
        body = soup.select_one('.txtnav')
        heading = soup.find('h1')
        if body is None or heading is None:
            raise SourceParseError('69 書吧正文結構不符')
        title = self.clean_title(heading.get_text(strip=True))
        for node in body.select('h1, .txtinfo, .bottom-ad, .contentadv, script, style, iframe, .page1'):
            node.decompose()
        # HTML inline markup must not split a sentence into TTS fragments.
        for node in body.select("br"):
            node.replace_with("\n")
        for node in body.select("p, div, blockquote"):
            node.insert_after("\n")
        text = "\n".join(line.strip() for line in body.get_text().splitlines() if line.strip())
        text = re.sub(r'(?:\n|^)[（(]本章完[）)]\s*$', '', text).strip()
        if not text:
            raise SourceParseError('69 書吧正文空白')
        return title, text

    def parse_full_novels(self, html, base_url="https://69shuba.com"):
        soup = self.soup(html)
        novels = []
        seen_ids = set()
        rank = 1
        for li in soup.select('li'):
            a_img = li.select_one('a.imgbox')
            if not a_img:
                continue
            href = a_img.get('href', '')
            match = re.search(r'/(?:book|txt)/(\d+)', href)
            if not match:
                continue
            bid = match[1]
            if bid in seen_ids:
                continue
            seen_ids.add(bid)

            title_el = li.select_one('h3 a') or li.select_one('h3')
            title = title_el.get_text(strip=True) if title_el else ''
            if not title:
                continue

            labels = [lbl.get_text(strip=True) for lbl in li.select('.labelbox label')]
            author = labels[0] if len(labels) > 0 else ''
            category = labels[1] if len(labels) > 1 else ''
            status = labels[2] if len(labels) > 2 else ''

            zxzj_el = li.select_one('.zxzj')
            latest_chapter = zxzj_el.get_text(' ', strip=True) if zxzj_el else ''
            latest_chapter = re.sub(r'^最近章[節节]\s*', '', latest_chapter).strip()

            desc_el = li.select_one('ol.ellipsis_2')
            desc = desc_el.get_text(strip=True) if desc_el else ''

            img = li.select_one('img')
            cover = img.get('data-src') or img.get('src') if img else ''
            if cover and cover.startswith('/'):
                cover = self.absolute_url(base_url, cover)

            # Strictly format as catalog URL ending in /
            catalog_url = f"https://69shuba.com/book/{bid}/"

            novels.append({
                'rank': rank,
                'book_id': bid,
                'title': title,
                'author': author,
                'category': category,
                'status': status,
                'latest_chapter': latest_chapter,
                'description': desc,
                'cover': cover,
                'catalog_url': catalog_url,
            })
            rank += 1
        return novels

    def fetch_full_novels(self, url="https://69shuba.com/novels/full"):
        try:
            from .http_client import fetch_page
        except ImportError:
            from http_client import fetch_page
        response = fetch_page(url, self)
        return self.parse_full_novels(response.content, base_url=url)


def fetch_69shuba_full_novels(url="https://69shuba.com/novels/full"):
    source = Shuba69Source()
    return source.fetch_full_novels(url)
