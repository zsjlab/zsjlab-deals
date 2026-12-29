import json
import shutil
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import datetime
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import wool_collect as collect
import wool_server as server
import wool_store as store
import wool_translate as translate
import wool_ui


FIRST = "2026-12-26T17:00:00+00:00"
SECOND = "2026-12-27T00:00:00+00:00"


def source(source_id="first", channel="ai", kind="rss", default_kind="info", limit=10):
    return {
        "id": source_id, "name": source_id.title(), "channel": channel, "kind": kind,
        "url": f"https://example.test/{source_id}", "default_kind": default_kind, "limit": limit,
    }


def item(title, **fields):
    return {"title": title, "link": "", "summary": "", "kind": "info", **fields}


def rss(title):
    return f"<rss><channel><item><title>{title}</title></item></channel></rss>"


class ParserTests(unittest.TestCase):
    def test_sources_schema(self):
        sources = collect.load_sources(Path(__file__).resolve().parents[1] / "sources.json")
        self.assertEqual(len(sources), 44)
        self.assertEqual(len({entry["id"] for entry in sources}), 44)
        expected = {"ai": 10, "vps": 7, "community": 7, "apps": 8, "games": 4, "edu": 5, "deals": 3}
        self.assertEqual({channel: sum(entry["channel"] == channel for entry in sources)
                          for channel in expected}, expected)
        for entry in sources:
            self.assertEqual(entry.keys(), source().keys())
            self.assertTrue(entry["url"].startswith("https://"))
            self.assertGreater(entry["limit"], 0)

    def test_epic_newest_before_limit(self):
        payload = [
            {"gameTitle": "Old", "freeDate": "2018-12-14"},
            {"gameTitle": "New", "freeDate": "2026-12-25", "epicId": "e1",
             "epicStoreLink": "https://example.test/game", "epicRating": 4.5},
            {"gameTitle": "Recent", "freeDate": "2026-11-01", "mappingSlug": "recent"},
        ]
        entries = collect.parse_source_payload(
            json.dumps(payload), source(kind="epic_json", limit=2, default_kind="freebie")
        )
        self.assertEqual([entry["title"] for entry in entries], ["New", "Recent"])
        self.assertEqual(entries[0]["ext_id"], "e1")
        self.assertIn("recent", entries[1]["ext_id"])
        self.assertEqual(entries[0]["published"], "2026-12-25")

    def test_gamerpower_metadata_and_empty_feed(self):
        payload = [
            {"id": 1, "title": "Weekend bundle", "worth": "N/A", "end_date": "N/A",
             "platforms": "PC", "description": "Three &amp; four",
             "gamerpower_url": "https://example.test/first"},
            {"id": 2, "title": "Premium bundle $5", "worth": "$29.99",
             "end_date": "2026-12-31", "open_giveaway_url": "https://example.test/second"},
        ]
        feed = source(kind="gamerpower_json", default_kind="freebie")
        first, second = collect.parse_source_payload(json.dumps(payload), feed)
        self.assertEqual((first["worth"], first["end_date"]), ("", ""))
        self.assertEqual(first["link"], "https://example.test/first")
        self.assertIn("PC", first["summary"])
        self.assertIn("Three & four", first["summary"])
        self.assertEqual((second["worth"], second["end_date"]), ("$29.99", "2026-12-31"))
        self.assertEqual(collect.parse_source_payload("[]", feed), [])
        self.assertEqual(collect.parse_source_payload(json.dumps(payload), {**feed, "limit": 0}), [])
        with self.assertRaises(ValueError):
            collect.parse_source_payload("null", feed)

    def test_html_and_untrusted_urls(self):
        for url in ("javascript:alert(1)", "data:text/html,test", "//example.test",
                    "https:///empty", "https://[invalid", "https://:443"):
            with self.subTest(url=url):
                self.assertEqual(collect.sanitize_url(url), "")
        self.assertEqual(collect.sanitize_url("https://example.test/x"), "https://example.test/x")
        self.assertEqual(
            collect.strip_html("<p>A&amp;B</p>&lt;script&gt;evil()&lt;/script&gt;<b>中文</b>"),
            "A&B 中文",
        )
        xml = """<rss xmlns:content="http://purl.org/rss/1.0/modules/content/">
        <channel><item><title>Example</title><link>javascript:bad()</link><description> </description>
        <content:encoded><![CDATA[<p>Backup</p><script>bad()</script>]]></content:encoded>
        </item></channel></rss>"""
        entry, = collect.parse_source_payload(xml, source())
        self.assertEqual((entry["link"], entry["summary"]), ("", "Backup"))

    def test_atom_with_and_without_namespace(self):
        for namespace in (' xmlns="http://www.w3.org/2005/Atom"', ""):
            xml = f"""<feed{namespace}><entry><id>test-id</id><title>Weekend bundle</title>
            <link rel="self" href="https://example.test/feed"/>
            <link href="https://example.test/item"/>
            <content type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml">
            <p>Details</p><script>DROP ME</script><p>{'x' * 300}</p></div></content>
            <updated>2026-12-27</updated></entry></feed>"""
            entry, = collect.parse_source_payload(xml, source(kind="atom"))
            self.assertEqual(entry["ext_id"], "test-id")
            self.assertEqual(entry["link"], "https://example.test/item")
            self.assertEqual(entry["published"], "2026-12-27")
            self.assertTrue(entry["summary"].startswith("Details "))
            self.assertNotIn("DROP ME", entry["summary"])
            self.assertEqual(len(entry["summary"]), 240)

    def test_extract_features(self):
        for title, default, expected in (
            ("100% off today", "release", "freebie"), ("限免", "info", "freebie"),
            ("Giveaway draw", "freebie", "trial"), ("Free trial", "info", "trial"),
            ("学生抽奖", "info", "trial"), ("Coupon: SAVE20", "info", "deal"),
            ("CLI release discount", "release", "release"),
            ("Official update", "info", "info"), ("Office tools", "info", "info"),
        ):
            with self.subTest(title=title):
                self.assertEqual(collect.extract_features(title, "", default)["kind"], expected)
        features = collect.extract_features("Offer for €19.99", "兑换码：ABCD-123", "info")
        self.assertEqual(features["worth"], "€19.99")
        self.assertEqual(features["promo_code"], "ABCD-123")


class TranslationTests(unittest.TestCase):
    def test_needs_translation(self):
        for value in ("", " \n\t", "123 !!!", "AI", "中文标题 abcdefghijklmnopqrst",
                      "abc中", "a!b!c!d!中"):
            with self.subTest(value=value):
                self.assertFalse(translate.needs_translation(value))
        for value in ("abc", "Free App", "abcde中"):
            with self.subTest(value=value):
                self.assertTrue(translate.needs_translation(value))

    def test_gtx_request_and_segments(self):
        response = json.dumps([[["免费", "Free"], [None], [""], ["应用", " apps"]]])
        with patch.object(translate, "urlopen", return_value=BytesIO(response.encode())) as open_url:
            self.assertEqual(translate.gtx_translate_raw("Free + apps\n", timeout=7), "免费应用")
        request, = open_url.call_args.args
        url = urlsplit(request.full_url)
        self.assertEqual((url.scheme, url.netloc, url.path), (
            "https", "translate.googleapis.com", "/translate_a/single",
        ))
        self.assertEqual(parse_qs(url.query), {
            "client": ["gtx"], "sl": ["auto"], "tl": ["zh-CN"], "dt": ["t"], "q": ["Free + apps\n"],
        })
        self.assertEqual(dict(request.header_items())["User-agent"], "Mozilla/5.0")
        self.assertEqual(open_url.call_args.kwargs, {"timeout": 7})

    def test_batching_normalizes_and_skips(self):
        raw = Mock(side_effect=["甲\n乙", "丙", "丁", "戊"])
        with patch.object(translate.time, "sleep") as sleep:
            result = translate.translate_texts(
                ["  a\n bc ", "无需翻译", "def", "ghij", "klmn", "longer than limit", ""],
                raw_translator=raw, batch_size=2, max_batch_chars=8, pause_seconds=0.1,
            )
        self.assertEqual(result, ["甲", "", "乙", "丙", "丁", "戊", ""])
        self.assertEqual([call.args[0] for call in raw.call_args_list], [
            "a bc\ndef", "ghij", "klmn", "longer than limit",
        ])
        self.assertEqual([call.args for call in sleep.call_args_list], [(0.1,)] * 3)
        raw.reset_mock()
        self.assertEqual(translate.translate_texts([], raw_translator=raw), [])
        raw.assert_not_called()

    def test_batch_fallback_on_mismatch_or_exception(self):
        for batch_result in ("merged", TimeoutError("batch offline")):
            with self.subTest(batch_result=batch_result):
                raw = Mock(side_effect=[batch_result, " 第一条 ", OSError("offline"), "第三条"])
                self.assertEqual(
                    translate.translate_texts(["first", "second", "third"], raw_translator=raw),
                    ["第一条", "", "第三条"],
                )
                self.assertEqual([call.args[0] for call in raw.call_args_list], [
                    "first\nsecond\nthird", "first", "second", "third",
                ])
        raw = Mock(side_effect=[TimeoutError("offline"), "重试成功"])
        self.assertEqual(translate.translate_texts(["single"], raw_translator=raw), ["重试成功"])


class StoreAndCollectionTests(unittest.TestCase):
    def setUp(self):
        # Inherit the temp directory ACL under restricted Windows runners.
        self.root = Path(tempfile.gettempdir()) / f"wool-test-{uuid4().hex}"
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.db = self.root / "wool.db"
        store.init_db(self.db)

    def test_dedup_preserves_status_and_merges_sources(self):
        connection = sqlite3.connect(self.db)
        try:
            self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone(), ("wal",))
        finally:
            connection.close()
        for status in ("starred", "read", "ignored"):
            title = f"Weekend Bundle {status}"
            self.assertEqual(store.upsert_items(self.db, FIRST, source(), [item(title)]), (1, 1))
            row, = store.query_items(self.db, q=title)["items"]
            self.assertTrue(store.set_item_status(self.db, row["id"], status))
            store.begin_run_mark_old(self.db, SECOND)
            duplicate = item(f" [WEEKEND] Bundle {status}!", link="https://example.test/deal",
                             summary="Details", worth="$10", promo_code="SAVE",
                             end_date="2026-12-31", published="2026-12-25")
            other = source("second", "deals")
            self.assertEqual(store.upsert_items(self.db, SECOND, other, [duplicate] * 2), (2, 0))
            row, = store.query_items(self.db, q=title)["items"]
            self.assertEqual(row["status"], status)
            self.assertEqual(row["first_seen_utc"], FIRST)
            self.assertEqual(row["last_seen_utc"], SECOND)
            self.assertEqual(row["is_new"], 0)
            self.assertEqual([entry["id"] for entry in row["sources"]], ["first", "second"])
            for key in ("link", "summary", "worth", "promo_code", "end_date", "published"):
                self.assertEqual(row[key], duplicate[key])
        self.assertNotEqual(store.make_fingerprint("Hi!", "a", "42"),
                            store.make_fingerprint("Hi!", "b", "42"))
        self.assertFalse(store.set_item_status(self.db, -1, "read"))
        with self.assertRaises(ValueError):
            store.set_item_status(self.db, 1, "unknown")

    def test_prune_keeps_stars_over_cap(self):
        store.upsert_items(self.db, FIRST, source(), [item(f"Starred item {n}") for n in range(3)])
        for row in store.query_items(self.db)["items"]:
            store.set_item_status(self.db, row["id"], "starred")
        store.upsert_items(self.db, SECOND, source(), [item("Latest unstarred item")])
        self.assertEqual(store.prune_old_items(self.db, keep_max=2), 1)
        self.assertEqual(store.query_items(self.db)["counts"]["all"], 3)
        self.assertEqual(store.prune_old_items(self.db, keep_max=0), 0)

    def test_query_filters_and_global_counts(self):
        store.upsert_items(self.db, FIRST, source(), [
            item("Storage discount", kind="deal", summary="Äpfel 100%", worth="免费"),
            item("Storage lottery", kind="trial", summary="blocked"),
        ])
        store.begin_run_mark_old(self.db, SECOND)
        store.upsert_items(self.db, SECOND, source("other", "deals"), [
            item("Desktop discount", kind="deal", promo_code="SAVE50"),
        ])
        row, = store.query_items(self.db, q="lottery")["items"]
        store.set_item_status(self.db, row["id"], "starred")
        self.assertEqual(store.query_items(self.db, channel="ai")["total"], 2)
        self.assertEqual(store.query_items(self.db, kind="deal")["total"], 2)
        self.assertEqual(store.query_items(self.db, status="starred")["total"], 1)
        self.assertEqual(store.query_items(self.db, q="äPFEL 100%")["total"], 1)
        self.assertEqual(store.query_items(self.db, q="save50")["total"], 1)
        self.assertEqual(store.query_items(self.db, q="oThEr")["total"], 1)
        self.assertEqual(store.query_items(self.db, block_words=["", "BLOCKED"])["total"], 2)
        self.assertEqual(
            store.query_items(self.db, status="starred", block_words=["blocked"])["total"], 1
        )
        result = store.query_items(self.db, channel="ai", kind="deal", offset=1, limit=1)
        self.assertEqual((result["total"], result["items"]), (1, []))
        self.assertEqual(result["counts"], {
            "all": 3, "unread": 2, "read": 0, "starred": 1, "ignored": 0, "new": 1, "with_code": 1,
            "by_channel": {"ai": 2, "deals": 1}, "by_kind": {"deal": 2, "trial": 1},
        })
        for filters, titles in (
            ({"only_new": True}, ["Desktop discount"]),
            ({"has_code": True}, ["Desktop discount"]),
            ({"watch_words": [" 免费 ", "sAvE50", "missing", " "]}, ["Desktop discount", "Storage discount"]),
            ({"watch_words": ["oThEr"]}, ["Desktop discount"]),
            ({"watch_words": ["äPFEL 100%"]}, ["Storage discount"]),
            ({"watch_words": ["missing"]}, []),
            ({"watch_words": [" ", ""]}, ["Desktop discount", "Storage lottery", "Storage discount"]),
            ({"watch_words": ["免费", "sAvE50"], "only_new": True}, ["Desktop discount"]),
            ({"watch_words": ["lottery"], "block_words": ["blocked"]}, []),
            ({"watch_words": ["lottery"], "block_words": ["blocked"], "status": "starred"}, ["Storage lottery"]),
        ):
            with self.subTest(filters=filters):
                filtered = store.query_items(self.db, **filters)
                self.assertEqual([row["title"] for row in filtered["items"]], titles)
                self.assertEqual(filtered["total"], len(titles))
                self.assertEqual(filtered["counts"], result["counts"])

    def test_legacy_migration_preserves_status(self):
        store.upsert_items(self.db, FIRST, source(), [item("Legacy item")])
        row, = store.query_items(self.db)["items"]
        store.set_item_status(self.db, row["id"], "starred")
        connection = sqlite3.connect(self.db)
        try:
            for column in ("title_zh", "summary_zh", "translated"):
                connection.execute(f"ALTER TABLE items DROP COLUMN {column}")
        finally:
            connection.close()
        store.init_db(self.db)
        store.init_db(self.db)
        migrated, = store.get_untranslated_items(self.db)
        self.assertEqual(
            tuple(migrated[key] for key in ("id", "status", "title_zh", "summary_zh", "translated")),
            (row["id"], "starred", "", "", 0),
        )

    def test_bilingual_search_and_block_words(self):
        store.upsert_items(self.db, FIRST, source(), [item("Storage discount", summary="Weekend offer")])
        row, = store.get_untranslated_items(self.db)
        self.assertEqual(
            store.save_item_translations(self.db, [
                (row["id"], "存储折扣", "周末特价", 1), (-1, "", "", 1),
            ]), 1,
        )
        for phrase in ("STORAGE", "weekend", "存储", "周末"):
            with self.subTest(phrase=phrase):
                self.assertEqual(store.query_items(self.db, q=phrase)["total"], 1)
                self.assertEqual(store.query_items(self.db, block_words=[phrase])["total"], 0)
        store.set_item_status(self.db, row["id"], "starred")
        self.assertEqual(
            store.query_items(self.db, status="starred", block_words=["存储", "周末"])["total"], 1,
        )

    def test_translation_caches_chinese_and_retries_title_failure(self):
        store.upsert_items(self.db, FIRST, source(), [item("English headline", summary="English details")])
        store.upsert_items(self.db, SECOND, source(), [item("全中文标题", summary="　")])
        raw = Mock(side_effect=TimeoutError("offline"))
        self.assertEqual(translate.translate_untranslated_items(
            self.db, max_items=1, raw_translator=raw, pause_seconds=0,
        ), 0)
        raw.assert_not_called()
        self.assertEqual(store.query_items(self.db, q="全中文")["items"][0]["translated"], 1)
        self.assertEqual(translate.translate_untranslated_items(
            self.db, raw_translator=raw, pause_seconds=0,
        ), 0)
        pending, = store.get_untranslated_items(self.db)
        self.assertEqual(pending["title"], "English headline")
        raw.side_effect = ["中文标题\n"]
        self.assertEqual(translate.translate_untranslated_items(
            self.db, raw_translator=raw, pause_seconds=0,
        ), 1)
        saved, = store.query_items(self.db, q="English headline")["items"]
        self.assertEqual((saved["title_zh"], saved["summary_zh"], saved["translated"]), ("中文标题", "", 1))
        self.assertEqual(store.get_untranslated_items(self.db), [])

    def test_summary_only_translation_retries(self):
        store.upsert_items(self.db, FIRST, source(), [item("中文标题", summary="English details")])
        raw = Mock(side_effect=[OSError("offline"), OSError("offline"), "中文详情"])
        for expected_count in (0, 1):
            self.assertEqual(translate.translate_untranslated_items(
                self.db, raw_translator=raw, pause_seconds=0,
            ), expected_count)
        saved, = store.query_items(self.db)["items"]
        self.assertEqual((saved["title_zh"], saved["summary_zh"], saved["translated"]), ("", "中文详情", 1))
        self.assertEqual([call.args[0] for call in raw.call_args_list], ["English details"] * 3)

    def test_title_retry_preserves_a_previously_translated_summary(self):
        store.upsert_items(self.db, FIRST, source(), [item("English headline", summary="English details")])
        raw = Mock(side_effect=["\n中文详情", "中文标题\n"])
        for expected_status in (0, 1):
            self.assertEqual(translate.translate_untranslated_items(
                self.db, raw_translator=raw, pause_seconds=0,
            ), 1)
            saved, = store.query_items(self.db)["items"]
            self.assertEqual((saved["summary_zh"], saved["translated"]), ("中文详情", expected_status))

    def collect(self, sources, fetcher, now, *, translate_limit=0, translator=None):
        config = self.root / "sources.json"
        config.write_text(json.dumps(sources), encoding="utf-8")
        return collect.collect_all(
            config, self.db, self.root / "reports", self.root / "site",
            fetcher=fetcher, now_utc=datetime.fromisoformat(now),
            translate_limit=translate_limit, translator=translator,
        )

    def test_collection_translates_digest_and_reuses_cache(self):
        payload = rss("Weekend offer").replace(
            "</item>", "<link>https://example.test/offer</link>"
            "<description>Details inside</description></item>",
        )
        raw = Mock(return_value="周末优惠\n详情在内")
        skipped = self.collect([source()], lambda url: payload, FIRST, translator=raw)
        self.assertEqual(skipped["summary"]["translated_count"], 0)
        raw.assert_not_called()
        snapshot = self.collect([source()], lambda url: payload, FIRST, translate_limit=120, translator=raw)
        raw.assert_called_once_with("Weekend offer\nDetails inside")
        self.assertEqual(snapshot["summary"]["translated_count"], 1)
        digest = collect.render_markdown_digest(snapshot)
        self.assertIn("[周末优惠](<https://example.test/offer>) *(Weekend offer)*", digest)
        self.assertIn("详情在内", digest)
        self.assertNotIn("Details inside", digest)
        cached = self.collect([source()], lambda url: payload, SECOND, translate_limit=120, translator=raw)
        self.assertEqual(cached["summary"]["translated_count"], 0)
        raw.assert_called_once()

    def test_cli_translation_controls(self):
        stats = {
            "total_sources": 0, "ok_sources": 0, "failed_sources": 0, "total_items": 0,
            "new_items": 0, "starred_items": 0, "translated_count": 2,
        }
        for flags, expected_limit in (([], 120), (["--translate-limit", "7"], 7),
                                      (["--translate-limit", "7", "--no-translate"], 0)):
            with self.subTest(flags=flags):
                with (patch.object(collect, "collect_all", return_value={"summary": stats}) as run,
                      patch("sys.stdout", new_callable=StringIO) as output):
                    self.assertEqual(collect.main(["--data-dir", str(self.root), "--summary", *flags]), 0)
                self.assertEqual(run.call_args.kwargs["translate_limit"], expected_limit)
                self.assertIn("翻译 2 条", output.getvalue())

    def test_partial_failures(self):
        def fetcher(url):
            if url.endswith("/offline"):
                with HTTPError(url, 503, "Offline", None, BytesIO()) as error:
                    raise error
            if url.endswith("/broken"):
                return "<rss>"
            return rss("Healthy source entry")

        snapshot = self.collect(
            [source("offline"), source("healthy"), source("broken")], fetcher, FIRST
        )
        self.assertEqual(snapshot["summary"]["ok_sources"], 1)
        self.assertEqual(snapshot["summary"]["failed_sources"], 2)
        self.assertEqual(snapshot["summary"]["total_items"], 1)
        broken, healthy, offline = store.query_items(self.db)["sources"]
        self.assertTrue(broken["error"])
        self.assertEqual(healthy["status"], "ok")
        self.assertIn("503", offline["error"])
        digest = (self.root / "reports" / "latest.md").read_text(encoding="utf-8")
        self.assertIn("Broken", digest)
        self.assertIn("Offline", digest)

    def test_full_collection_and_second_run(self):
        initial = self.collect([source()], lambda url: rss("First run item"), FIRST)
        self.assertEqual(initial["date_cst"], "2026-12-27")
        self.assertEqual(initial["generated_at_cst"], "2026-12-27 01:00 CST")
        self.assertEqual(initial["summary"]["new_items"], 1)
        second_payload = rss("Second run item").replace(
            "</channel>", "<item><title>First run item</title></item></channel>"
        )
        snapshot = self.collect([source()], lambda url: second_payload, SECOND)
        self.assertEqual(snapshot["summary"]["total_items"], 2)
        self.assertEqual([entry["is_new"] for entry in snapshot["items"]], [1, 0])
        report = (self.root / "reports" / "latest.md").read_text(encoding="utf-8")
        self.assertTrue(report.startswith("# 全品类羊毛收集站日报 (2026-12-27)"))
        self.assertIn("Second run item", report)
        self.assertNotIn("First run item", report)
        self.assertEqual(
            report, (self.root / "reports" / "2026-12-27.md").read_text(encoding="utf-8")
        )
        self.assertEqual(
            json.loads((self.root / "site" / "data.json").read_text(encoding="utf-8")), snapshot
        )
        lines = (self.root / "runs.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        for line in lines:
            self.assertIsInstance(json.loads(line), dict)


class ServerTests(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.gettempdir()) / f"wool-test-{uuid4().hex}"
        root.mkdir()
        self.addCleanup(shutil.rmtree, root)
        self.app = server._AppState(root, root / "sources.json")
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(self.app))
        self.addCleanup(httpd.server_close)
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(httpd.shutdown)
        self.host, self.port = httpd.server_address

    def request(self, path, method="GET", payload=None):
        with closing(HTTPConnection(self.host, self.port, timeout=5)) as connection:
            body = json.dumps(payload) if payload is not None else None
            connection.request(method, path, body, {"Content-Type": "application/json"})
            response = connection.getresponse()
            return response.status, response.getheader("Content-Type"), response.read()

    def test_health(self):
        store.record_source_run(self.app.db_path, SECOND, source(), "ok", "", 1, 1)
        store.record_source_run(self.app.db_path, FIRST, source("offline"), "error", "offline", 0, 0)
        store.upsert_items(self.app.db_path, SECOND, source(), [item("Latest item")])
        status, content_type, body = self.request("/api/health")
        self.assertEqual((status, content_type), (200, "application/json; charset=utf-8"))
        self.assertEqual(json.loads(body), {
            "ok": True, "total_sources": 2, "ok_sources": 1, "last_run_utc": SECOND, "item_count": 1,
        })

    def test_items_filters(self):
        db = self.app.db_path
        store.upsert_items(db, FIRST, source(), [item("Old coupon", promo_code="SAVE10")])
        store.begin_run_mark_old(db, SECOND)
        store.upsert_items(db, SECOND, source(), [
            item("New coupon", promo_code="SAVE20"),
            item("免费工具"),
            item("Other coupon", promo_code="EXTRA"),
        ])
        for query, titles in (
            ({"only_new": "1"}, ["Other coupon", "免费工具", "New coupon"]),
            ({"has_code": "1"}, ["Other coupon", "New coupon", "Old coupon"]),
            ({"watch": "免费，missing\nsAvE"}, ["免费工具", "New coupon", "Old coupon"]),
            ({"only_new": "TrUe", "has_code": "TRUE", "watch": "免费,sAvE"}, ["New coupon"]),
            ({"only_new": "0", "has_code": "false", "watch": " "},
             ["Other coupon", "免费工具", "New coupon", "Old coupon"]),
        ):
            with self.subTest(query=query):
                status, _, body = self.request("/api/items?" + urlencode(query))
                self.assertEqual(status, 200)
                result = json.loads(body)
                self.assertEqual([row["title"] for row in result["items"]], titles)
                self.assertEqual(result["total"], len(titles))
                self.assertEqual(result["counts"]["with_code"], 3)

    def test_digest(self):
        status, content_type, body = self.request("/api/digest")
        self.assertEqual((status, content_type), (404, "application/json; charset=utf-8"))
        self.assertEqual(json.loads(body), {"error": "digest not found"})

        digest = "# 羊毛日报\n".encode("utf-8")
        self.app.reports_dir.mkdir()
        (self.app.reports_dir / "latest.md").write_bytes(digest)
        self.assertEqual(self.request("/api/digest"), (200, "text/markdown; charset=utf-8", digest))

    def test_mark_item(self):
        db = self.app.db_path
        store.upsert_items(db, FIRST, source(), [item("Item to star")])
        row, = store.query_items(db)["items"]
        status, _, body = self.request(f"/api/items/{row['id']}/mark", "POST", {"status": "starred"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"ok": True, "id": row["id"], "status": "starred"})
        status, _, body = self.request("/api/items?status=starred")
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in json.loads(body)["items"]], [row["id"]])

    def test_workbench_html_modes(self):
        live = wool_ui.render_workbench_html(False)
        static = wool_ui.render_workbench_html(True)
        self.assertIn("const STATIC_MODE = false;", live)
        self.assertIn("const STATIC_MODE = true;", static)
        self.assertEqual(self.request("/"), (200, "text/html; charset=utf-8", live.encode("utf-8")))
