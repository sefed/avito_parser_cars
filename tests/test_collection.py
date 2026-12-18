import io
import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from main import collect, main


URL = "https://www.avito.ru/moskva/avtomobili"


def search_html(first_id, total, next_url=None):
    html = "".join(
        f'<div data-marker="item" data-item-id="{item_id}">'
        f'<a data-marker="item-title" href="{URL}/car_{item_id}">Car {item_id}</a></div>'
        for item_id in range(first_id, first_id + total)
    )
    if next_url:
        html += f'<a data-marker="pagination-button/next" href="{next_url}">Далее</a>'
    return html


class CollectionTests(unittest.TestCase):
    def run_collection(self, pages=None, limit=None):
        urls = [URL, URL + "?p=2", URL + "?p=3"]
        documents = {url: search_html(index * 12 + 1, 12,
                                     urls[index + 1] if index < 2 else None)
                     for index, url in enumerate(urls)}
        loaded = []

        def load(url, listing=None):
            loaded.append(url)
            return documents[url], url

        results = {}
        collect(load, URL, SimpleNamespace(pages=pages, limit=limit, details=False), results)
        return results, loaded

    def test_unlimited_collection_reads_every_item_and_all_pages(self):
        results, loaded = self.run_collection()
        self.assertEqual(len(results), 36)
        self.assertEqual(len(loaded), 3)

    def test_explicit_page_limit_still_collects_entire_page(self):
        results, loaded = self.run_collection(pages=1)
        self.assertEqual(len(results), 12)
        self.assertEqual(loaded, [URL])

    def test_explicit_item_limit_can_stop_partway_through_next_page(self):
        results, loaded = self.run_collection(limit=15)
        self.assertEqual(len(results), 15)
        self.assertEqual(len(loaded), 2)

    def test_next_page_arrow_continues_past_50_until_limit_300(self):
        urls = [f"{URL}?s=104&p={page}" for page in range(1, 8)]
        loaded = []

        def load(url):
            index = urls.index(url)
            loaded.append(url)
            html = search_html(index * 50 + 1, 50)
            html += f'<a data-marker="pagination-button/nextPage" href="?s=104&amp;p={index + 2}"></a>'
            return html, url

        results = {}
        collect(load, urls[0], SimpleNamespace(pages=None, limit=300, details=False), results)
        self.assertEqual(len(results), 300)
        self.assertEqual(loaded, urls[:6])

    def test_repeated_page_does_not_loop_forever(self):
        results = {}
        collect(lambda url: (search_html(1, 12, URL), url), URL,
                SimpleNamespace(pages=None, limit=None, details=False), results)
        self.assertEqual(len(results), 12)

    def test_ctrl_c_saves_all_previously_collected_items_with_cli_defaults(self):
        @contextmanager
        def loader(*args, **kwargs):
            def load(url, listing=None):
                if url != URL:
                    raise KeyboardInterrupt
                return search_html(1, 12, URL + "?p=2"), url
            yield load

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch("main.browser_loader", loader), \
                    patch("sys.argv", ["main.py", "--no-postgres", "--no-details", "--output-dir", str(root),
                                       "--log-dir", str(root / "logs")]), \
                    patch("sys.stdout", new_callable=io.StringIO), \
                    patch("sys.stderr", new_callable=io.StringIO):
                self.assertEqual(main(), 130)
            with closing(sqlite3.connect(root / "cars.sqlite3")) as database:
                self.assertEqual(database.execute("SELECT count(*) FROM listings").fetchone()[0], 12)
            self.assertTrue((root / "cars.csv").is_file())
