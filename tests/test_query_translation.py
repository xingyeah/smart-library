"""English search queries without on-device Apple translation: DeepSeek translates them, once each."""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import search.query_translation as qt  # noqa: E402
import search_engine as se  # noqa: E402

QUESTION = "biography of Steve Jobs"


class DeepSeekQueryTranslationTest(unittest.TestCase):
    def setUp(self):
        self.stored = {}
        for patch in (
            mock.patch.object(qt, "_paused_until", 0.0),
            mock.patch.object(qt, "get_cached_translation", side_effect=lambda text, *_: self.stored.get(text)),
            mock.patch.object(qt, "save_cached_translation", side_effect=self._store),
            mock.patch.object(qt.deepseek_client, "api_key", return_value="test-key"),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        se._QUERY_TRANSLATION_CACHE.clear()
        self.addCleanup(se._QUERY_TRANSLATION_CACHE.clear)

    def _store(self, text, translation, *_, **__):
        self.stored[text] = {"translation": translation}

    def _translate(self, chat_result, apple=()):
        with mock.patch.object(qt.deepseek_client, "chat", **chat_result) as chat, \
                mock.patch("translator._translate_batch_via_apple", return_value=list(apple)):
            return se._translate_english_query(QUESTION), chat

    def test_deepseek_translates_when_apple_cannot(self):
        translation, chat = self._translate({"return_value": (" 史蒂夫·乔布斯传记\n", {})})
        self.assertEqual(translation, "史蒂夫·乔布斯传记")
        self.assertLessEqual(chat.call_args.kwargs["timeout"], 5)  # the reader is waiting for the search

    def test_deepseek_is_not_asked_when_apple_answers(self):
        translation, chat = self._translate({"return_value": ("不该用到", {})}, apple=["乔布斯传"])
        self.assertEqual(translation, "乔布斯传")
        chat.assert_not_called()

    def test_a_stored_translation_is_not_paid_for_again(self):
        self._translate({"return_value": ("乔布斯传记", {})})
        se._QUERY_TRANSLATION_CACHE.clear()  # as after a restart
        translation, chat = self._translate({"return_value": ("另一个译文", {})})
        self.assertEqual(translation, "乔布斯传记")
        chat.assert_not_called()

    def test_a_failure_falls_back_and_later_searches_do_not_wait_again(self):
        translation, _ = self._translate({"side_effect": TimeoutError("offline")})
        self.assertEqual(translation, "")
        translation, chat = self._translate({"return_value": ("乔布斯传记", {})})
        self.assertEqual(translation, "")
        chat.assert_not_called()

    def test_an_answer_without_chinese_is_not_used(self):
        translation, _ = self._translate({"return_value": ("Steve Jobs", {})})
        self.assertEqual(translation, "")
        self.assertEqual(self.stored, {})

    def test_without_a_key_nothing_is_sent(self):
        with mock.patch.object(qt.deepseek_client, "api_key", return_value=None):
            translation, chat = self._translate({"return_value": ("乔布斯传记", {})})
        self.assertEqual(translation, "")
        chat.assert_not_called()


if __name__ == "__main__":
    unittest.main()
