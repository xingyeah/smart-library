import time
import unittest
from unittest import mock


class TestEnricherAdapters(unittest.TestCase):
    def test_enriched_book_meta_data_structure(self):
        from enrichers.base import EnrichedBookMeta

        meta = EnrichedBookMeta(
            source="test_source",
            external_id="12345",
            rating=8.5,
            raw_rating=4.25,
            votes=100,
            description="A great test book",
            reviews=[{"author": "Tom", "rating": 5, "content": "Inspiring!"}],
            status="success",
        )
        self.assertEqual(meta.source, "test_source")
        self.assertEqual(meta.rating, 8.5)
        self.assertEqual(len(meta.reviews), 1)
        d = meta.to_dict()
        self.assertEqual(d["external_id"], "12345")
        self.assertEqual(d["votes"], 100)

    @mock.patch("urllib.request.urlopen")
    def test_google_books_enricher_by_isbn(self, mock_urlopen):
        from enrichers.google_books import GoogleBooksEnricher

        mock_resp_data = {
            "totalItems": 1,
            "items": [
                {
                    "id": "gb_vol_123",
                    "volumeInfo": {
                        "title": "Rewire",
                        "authors": ["Nicole Vignola"],
                        "averageRating": 4.5,
                        "ratingsCount": 210,
                        "description": "Break the cycle and alter your thoughts through neuroplasticity.",
                        "categories": ["Psychology"],
                    },
                }
            ],
        }
        import json

        cm = mock.MagicMock()
        cm.__enter__.return_value.read.return_value = json.dumps(mock_resp_data).encode("utf-8")
        mock_urlopen.return_value = cm

        enricher = GoogleBooksEnricher(timeout_sec=5.0)
        from enrichers.base import BookQuery
        res = enricher.fetch(BookQuery(isbn="9780593712856", title="Rewire", author="Nicole Vignola", lang="en"))
        self.assertIsNotNone(res)
        self.assertEqual(res.source, "google_books")
        self.assertEqual(res.external_id, "gb_vol_123")
        self.assertEqual(res.raw_rating, 4.5)
        self.assertEqual(res.rating, 9.0)  # 5分制归一化为10分制
        self.assertEqual(res.votes, 210)
        self.assertTrue(res.description.startswith("Break the cycle"))
        self.assertEqual(res.status, "success")

    def _google_fetch(self, volumes, query):
        import json
        from enrichers.google_books import GoogleBooksEnricher

        cm = mock.MagicMock()
        cm.__enter__.return_value.read.return_value = json.dumps({"items": volumes}).encode("utf-8")
        with mock.patch("urllib.request.urlopen", return_value=cm):
            return GoogleBooksEnricher(timeout_sec=5.0).fetch(query)

    def test_google_books_title_search_skips_other_books_and_takes_the_matching_volume(self):
        from enrichers.base import BookQuery

        volumes = [
            {"id": "wrong", "volumeInfo": {"title": "Experiments in Love", "authors": ["Someone Else"], "averageRating": 5}},
            {"id": "right", "volumeInfo": {"title": "Tiny Experiments", "subtitle": "How to Live Freely",
                                           "authors": ["Anne-Laure Le Cunff"], "averageRating": 4.0, "ratingsCount": 90}},
        ]
        res = self._google_fetch(volumes, BookQuery(title="微型实验 (Tiny Experiments: How to Live Freely)", author="Anne-Laure Le Cunff"))
        self.assertEqual((res.external_id, res.status), ("right", "success"))

    def test_google_books_title_search_without_a_matching_volume_finds_nothing(self):
        from enrichers.base import BookQuery

        volumes = [{"id": "wrong", "volumeInfo": {"title": "Other Book", "authors": ["Other Author"], "averageRating": 5}}]
        self.assertIsNone(self._google_fetch(volumes, BookQuery(title="Tiny Experiments", author="Anne-Laure Le Cunff")))

    def test_google_books_unrated_volume_is_not_a_success(self):
        from enrichers.base import BookQuery

        volumes = [{"id": "v", "volumeInfo": {"title": "Tiny Experiments", "authors": ["Anne-Laure Le Cunff"],
                                              "description": "A long enough description of the book."}}]
        res = self._google_fetch(volumes, BookQuery(title="Tiny Experiments", author="Anne-Laure Le Cunff"))
        self.assertEqual(res.status, "not_found")

    @mock.patch("urllib.request.urlopen")
    def test_douban_enricher_fetch_with_reviews(self, mock_urlopen):
        from enrichers.douban import DoubanEnricher
        import json

        # Mock suggest response
        suggest_json = json.dumps([{"id": "36890011", "title": "重塑回路"}]).encode("utf-8")
        # Mock subject HTML with rating, votes and short reviews
        subject_html = """
        <html>
            <span property="v:itemreviewed">重塑回路</span>
            <strong class="ll rating_num" property="v:average"> 8.6 </strong>
            <span property="v:votes">1200</span>
            <div id="link-report">
                <span class="all hidden">
                    <div class="intro">
                        <p>探讨神经可塑性的经典之作，引导读者建立积极认知。</p>
                    </div>
                </span>
            </div>
            <div id="comments-section">
                <div class="comment-item">
                    <span class="comment-info">
                        <a href="#">认知派读者</a>
                        <span class="allstar50 rating" title="力荐"></span>
                    </span>
                    <span class="short">非常受用，练习很有针对性。</span>
                </div>
            </div>
        </html>
        """.encode("utf-8")

        cm1 = mock.MagicMock()
        cm1.__enter__.return_value.read.return_value = suggest_json

        cm2 = mock.MagicMock()
        cm2.__enter__.return_value.read.return_value = subject_html

        mock_urlopen.side_effect = [cm1, cm2]

        enricher = DoubanEnricher(timeout_sec=5.0)
        from enrichers.base import BookQuery
        res = enricher.fetch(BookQuery(isbn="", title="重塑回路", author="妮可·维尼奥拉", lang="zh-CN"))
        self.assertIsNotNone(res)
        self.assertEqual(res.source, "douban")
        self.assertEqual(res.external_id, "36890011")
        self.assertEqual(res.rating, 8.6)
        self.assertEqual(res.votes, 1200)
        self.assertIn("经典之作", res.description)
        self.assertEqual(len(res.reviews), 1)
        self.assertEqual(res.reviews[0]["author"], "认知派读者")
        self.assertEqual(res.reviews[0]["content"], "非常受用，练习很有针对性。")

    @staticmethod
    def _page(body: bytes) -> mock.MagicMock:
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = body
        return response

    def test_douban_comments_without_text_do_not_stall_the_parser(self):
        from enrichers.douban import DoubanEnricher

        comment = '<span class="comment-info"><a href="/people/x/">{}</a></span><p><span class="{}">{}</span></p>'
        page = (
            comment.format("甲", "full", "没有短评标记")
            + comment.format("乙", "short", " 值得<b>一读</b> ")
            + comment.format("丙", "full", "没有短评标记") * 5
            + '<div><a href="/review/1/">评论标题</a></div>' * 4000
        )
        started = time.perf_counter()
        reviews = DoubanEnricher()._parse_reviews(page)

        self.assertLess(time.perf_counter() - started, 1.0)
        self.assertEqual([(r["author"], r["content"]) for r in reviews], [("乙", "值得一读")])

    @mock.patch("urllib.request.urlopen")
    def test_douban_block_pages_are_errors_not_misses(self, mock_urlopen):
        from enrichers.base import BookQuery
        from enrichers.douban import DoubanBlockedError, DoubanEnricher

        query = BookQuery(isbn="", title="重塑回路", author="", lang="zh-CN")
        enricher = DoubanEnricher(timeout_sec=5.0)
        mock_urlopen.side_effect = [self._page("<html>检测到有异常请求</html>".encode("utf-8"))]
        with self.assertRaises(DoubanBlockedError):  # suggest answered with HTML
            enricher.fetch(query)
        mock_urlopen.side_effect = [
            self._page(b'[{"id": "36890011", "title": "\xe9\x87\x8d\xe5\xa1\x91\xe5\x9b\x9e\xe8\xb7\xaf"}]'),
            self._page("<html>验证码</html>".encode("utf-8")),
        ]
        with self.assertRaises(DoubanBlockedError):  # subject page without a title
            enricher.fetch(query)

    @mock.patch("urllib.request.urlopen")
    def test_douban_isbn_miss_falls_back_to_title_search(self, mock_urlopen):
        from enrichers.base import BookQuery
        from enrichers.douban import DoubanEnricher
        import json

        title_suggest = json.dumps(
            [{"id": "35506252", "title": "岩田先生", "author_name": "[日] HOBO日刊ITOI新闻(编)"}]
        ).encode("utf-8")
        subject_html = (
            '<html><span property="v:itemreviewed">岩田先生</span>'
            '<strong property="v:average">8.8</strong><span property="v:votes">9000</span></html>'
        ).encode("utf-8")
        mock_urlopen.side_effect = [self._page(b"[]"), self._page(title_suggest), self._page(subject_html)]

        res = DoubanEnricher(timeout_sec=5.0).fetch(
            BookQuery(isbn="9787544787581", title="岩田先生", author="HOBO日刊ITOI新闻", lang="zh-CN")
        )
        self.assertIsNotNone(res)
        self.assertEqual((res.external_id, res.rating), ("35506252", 8.8))
        self.assertEqual(mock_urlopen.call_count, 3)

    @mock.patch("urllib.request.urlopen")
    def test_douban_traditional_title_falls_back_to_simplified(self, mock_urlopen):
        from enrichers.base import BookQuery
        from enrichers.douban import DoubanEnricher
        import json

        simp_suggest = json.dumps(
            [{"id": "35499999", "title": "来问问哲学家", "author_name": "伊恩·奥拉索夫"}]
        ).encode("utf-8")
        subject_html = (
            '<html><span property="v:itemreviewed">来问问哲学家</span>'
            '<strong property="v:average">8.2</strong><span property="v:votes">500</span></html>'
        ).encode("utf-8")
        mock_urlopen.side_effect = [self._page(b"[]"), self._page(simp_suggest), self._page(subject_html)]

        res = DoubanEnricher(timeout_sec=5.0).fetch(
            BookQuery(isbn="", title="來問問哲學家", author="伊恩．奧拉索夫", lang="zh-TW")
        )
        self.assertIsNotNone(res)
        self.assertEqual((res.external_id, res.rating), ("35499999", 8.2))

    @mock.patch("urllib.request.urlopen")
    def test_open_library_enricher_by_isbn(self, mock_urlopen):
        from enrichers.open_library import OpenLibraryEnricher
        import json

        ol_resp = {
            "ISBN:9780140328721": {
                "bib_key": "ISBN:9780140328721",
                "info_url": "https://openlibrary.org/books/OL123M",
                "details": {
                    "title": "Fantastic Mr Fox",
                    "description": "Roald Dahl's classic tale.",
                },
            }
        }
        cm = mock.MagicMock()
        cm.__enter__.return_value.read.return_value = json.dumps(ol_resp).encode("utf-8")
        mock_urlopen.return_value = cm

        enricher = OpenLibraryEnricher(timeout_sec=5.0)
        from enrichers.base import BookQuery
        res = enricher.fetch(BookQuery(isbn="9780140328721", title="Fantastic Mr Fox", author="Roald Dahl"))
        self.assertIsNotNone(res)
        self.assertEqual(res.source, "open_library")
        self.assertIn("classic tale", res.description)


if __name__ == "__main__":
    unittest.main()
