"""Daily AI spend cap: calls that start together must not all pass a check made on the recorded spend alone."""

import sys
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import deepseek_client as ds  # noqa: E402

TINY_CAP_CNY = 0.03  # one 4000-token call reserves about 0.032


class SpendReservationTest(unittest.TestCase):
    def test_second_concurrent_call_is_refused_until_the_first_finishes(self):
        in_flight, release = threading.Event(), threading.Event()

        def slow_send(*_args):
            in_flight.set()
            release.wait(5)
            return {"choices": [{"message": {"content": "ok"}}], "usage": {}}

        with mock.patch.object(ds, "DAILY_CAP_CNY", TINY_CAP_CNY), \
             mock.patch.object(ds, "api_key", return_value="test-key"), \
             mock.patch.object(ds, "today_cost", return_value=0.0), \
             mock.patch.object(ds, "record_usage"), \
             mock.patch.object(ds, "_send_deepseek_request", slow_send):
            first = threading.Thread(target=ds.chat, args=([{"role": "user", "content": "a"}],), kwargs={"feature": "search"})
            first.start()
            self.assertTrue(in_flight.wait(5))
            with self.assertRaises(ds.DailyCapReached):
                ds.chat([{"role": "user", "content": "b"}], feature="search")
            release.set()
            first.join(5)
            content, _ = ds.chat([{"role": "user", "content": "c"}], feature="search")
        self.assertEqual(content, "ok")
        self.assertEqual(ds._reserved_cny.get("capped", 0.0), 0.0)

    def test_uncapped_feature_is_never_refused(self):
        reply = {"choices": [{"message": {"content": "ok"}}], "usage": {}}
        with mock.patch.object(ds, "DAILY_CAP_CNY", 0.0), \
             mock.patch.object(ds, "api_key", return_value="test-key"), \
             mock.patch.object(ds, "_send_deepseek_request", return_value=reply):
            self.assertEqual(ds.chat([{"role": "user", "content": "x"}])[0], "ok")

    def test_send_deepseek_request_uses_imported_httpx_timeout(self):
        fake_resp = mock.MagicMock()
        fake_resp.json.return_value = {"choices": [{"message": {"content": "ok"}}], "usage": {}}
        fake_client = mock.MagicMock()
        fake_client.post.return_value = fake_resp
        req = urllib.request.Request("https://api.deepseek.com/chat/completions", data=b"{}", headers={"Content-Type": "application/json"})
        with mock.patch.object(ds, "_get_httpx_client", return_value=fake_client):
            out = ds._send_deepseek_request(req, 42.0)
        self.assertEqual(out["choices"][0]["message"]["content"], "ok")
        self.assertIn("timeout", fake_client.post.call_args.kwargs)


class DroppedConnectionTest(unittest.TestCase):
    def _send(self, *outcomes):
        client = mock.MagicMock()
        client.post.side_effect = outcomes
        with mock.patch.object(ds, "_get_httpx_client", return_value=client), mock.patch.object(ds.time, "sleep"):
            try:
                return client, ds._send_deepseek_request(urllib.request.Request(ds.DEEPSEEK_URL, data=b"{}"), 5.0)
            except httpx.HTTPError as error:
                return client, error

    def test_a_connection_cut_before_the_request_is_tried_again(self):
        reply = mock.MagicMock()
        reply.json.return_value = {"choices": []}
        client, result = self._send(httpx.ConnectError("EOF occurred in violation of protocol"), reply)
        self.assertEqual((client.post.call_count, result), (2, {"choices": []}))

    def test_a_reply_lost_after_the_request_is_not_paid_for_twice(self):
        client, result = self._send(httpx.ReadError("connection reset"))
        self.assertEqual(client.post.call_count, 1)
        self.assertIsInstance(result, httpx.ReadError)

    def test_a_connection_that_stays_down_is_reported_as_a_network_failure(self):
        from http_api.handlers.books import _enrich_refresh_error

        client, result = self._send(*[httpx.ConnectError("EOF occurred")] * 3)
        self.assertEqual(client.post.call_count, 3)
        self.assertEqual(_enrich_refresh_error(result), (502, "AI 网络连接失败：EOF occurred"))


if __name__ == "__main__":
    unittest.main()
