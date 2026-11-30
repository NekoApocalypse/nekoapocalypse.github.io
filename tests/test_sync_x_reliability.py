from __future__ import annotations

import datetime as dt
import io
import json
import pathlib
import tempfile
import unittest
import urllib.error
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from unittest import mock

from scripts import sync_x_recent as sync


class ReliabilityTest(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        root = pathlib.Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.snapshot = json.loads(sync.JSON_PATH.read_text(encoding="utf-8"))
        self.index = sync.INDEX_PATH.read_text(encoding="utf-8")
        for name, filename in (("JSON_PATH", "snapshot.json"),
                               ("INDEX_PATH", "index.html"),
                               ("HEALTH_PATH", "health.json")):
            self.stack.enter_context(mock.patch.object(sync, name, root / filename))
        sync.JSON_PATH.write_text(json.dumps(self.snapshot), encoding="utf-8")
        sync.INDEX_PATH.write_text(self.index, encoding="utf-8")
        self.stack.enter_context(mock.patch.dict(sync.os.environ, {"GITHUB_STEP_SUMMARY": str(root / "summary.md")}))
        self.sleep = self.stack.enter_context(mock.patch.object(sync.time, "sleep"))
        self.log = io.StringIO()
        self.stack.enter_context(redirect_stderr(self.log))
        self.stack.enter_context(redirect_stdout(self.log))

    def heartbeat(self, age):
        sync.HEALTH_PATH.write_text(json.dumps({
            "last_success_at": (dt.datetime.now(dt.timezone.utc) - age).isoformat(),
        }), encoding="utf-8")

    def fail_fetch(self):
        return self.stack.enter_context(mock.patch.object(
            sync, "discover_profile_status_ids", side_effect=sync.RemoteSyncError("HTTP 429")))

    def test_transient_failure_retries_and_preserves_all_files(self):
        self.heartbeat(dt.timedelta(hours=1))
        before = {p: p.read_bytes() for p in (sync.JSON_PATH, sync.INDEX_PATH, sync.HEALTH_PATH)}
        discover = self.fail_fetch()
        self.assertEqual(sync.main(), 0)
        self.assertEqual(discover.call_count, 4)
        self.assertEqual(self.sleep.call_args_list, [mock.call(5), mock.call(15), mock.call(45)])
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)
        self.assertIn("HTTP 429", self.log.getvalue())
        self.assertIn("kept existing content", self.log.getvalue())

    def test_failure_without_recent_verified_success_alerts(self):
        self.fail_fetch()
        for age in (dt.timedelta(hours=24), dt.timedelta(hours=30), dt.timedelta(hours=-1)):
            with self.subTest(age=age):
                self.heartbeat(age)
                self.assertEqual(sync.main(), 1)
        sync.HEALTH_PATH.unlink()
        self.assertEqual(sync.main(), 1)
        sync.HEALTH_PATH.write_text("invalid json", encoding="utf-8")
        self.assertEqual(sync.main(), 1)

    def test_missing_snapshot_cannot_be_suppressed(self):
        self.heartbeat(dt.timedelta(hours=1))
        sync.JSON_PATH.unlink()
        self.fail_fetch()
        self.assertEqual(sync.main(), 1)

    def test_success_after_retry_refreshes_heartbeat_even_without_content_changes(self):
        self.heartbeat(dt.timedelta(days=5))
        with mock.patch.object(sync, "sync_once", side_effect=[sync.RemoteSyncError("temporary"), 0]):
            self.assertEqual(sync.main(), 0)
        self.sleep.assert_called_once_with(5)
        self.assertTrue(sync.can_keep_snapshot(dt.datetime.now(dt.timezone.utc)))

    def test_programming_error_is_not_suppressed(self):
        self.heartbeat(dt.timedelta(hours=1))
        with mock.patch.object(sync, "sync_once", side_effect=TypeError("bug")):
            with self.assertRaises(TypeError):
                sync.main()
        self.sleep.assert_not_called()

    def test_partial_tweet_failure_does_not_overwrite_content(self):
        before = (sync.JSON_PATH.read_bytes(), sync.INDEX_PATH.read_bytes())
        latest = self.snapshot["latest"]["id"]
        with mock.patch.object(sync, "discover_profile_status_ids", return_value=("1", [latest])), \
             mock.patch.object(sync, "fetch_normalized_tweet", side_effect=[self.snapshot["pinned"], sync.RemoteSyncError("HTTP 503")]):
            with self.assertRaises(sync.RemoteSyncError):
                sync.sync_once()
        self.assertEqual(before, (sync.JSON_PATH.read_bytes(), sync.INDEX_PATH.read_bytes()))

    def test_stale_discovery_is_not_counted_as_success(self):
        with mock.patch.object(sync, "discover_profile_status_ids", return_value=("1", ["2"])):
            with self.assertRaisesRegex(sync.RemoteSyncError, "Stale profile"):
                sync.sync_once()

    def test_discovery_logs_errors_and_falls_back(self):
        responses = [sync.RemoteSyncError("HTTP 429"), b"Login required", b"/NekoStranding/status/300"]
        with mock.patch.object(sync, "http_get", side_effect=responses):
            _, ids = sync.discover_profile_status_ids(sync.HANDLE)
        self.assertEqual(ids, ["300"])
        self.assertIn("HTTP 429", self.log.getvalue())
        self.assertIn("no post links", self.log.getvalue())

    def test_http_error_keeps_status_and_endpoint(self):
        with mock.patch.object(sync.urllib.request, "urlopen", side_effect=urllib.error.HTTPError(
            "https://r.jina.ai/", 429, "Too Many Requests", {}, None
        )):
            with self.assertRaisesRegex(sync.RemoteSyncError, "GET https://r.jina.ai/: HTTP 429"):
                sync.http_get("https://r.jina.ai/")

    def test_empty_or_wrong_tweet_payloads_are_rejected(self):
        for raw in (b"{}", b"[]", b"not json", b'{"tweet":{"id":"wrong","text":"hi","created_timestamp":123}}'):
            with self.subTest(raw=raw), mock.patch.object(sync, "http_get", return_value=raw):
                with self.assertRaises(sync.RemoteSyncError):
                    sync.fetch_normalized_tweet(sync.HANDLE, "300")

    def test_successful_unchanged_fetch_updates_health_not_snapshot(self):
        recent = self.snapshot["recent"]
        with mock.patch.object(sync, "discover_profile_status_ids", return_value=(self.snapshot["pinned"]["id"], [t["id"] for t in recent])), \
             mock.patch.object(sync, "fetch_normalized_tweet", side_effect=[self.snapshot["pinned"], *recent]):
            self.assertEqual(sync.main(), 0)
        self.assertEqual(json.loads(sync.JSON_PATH.read_text(encoding="utf-8")), self.snapshot)
        self.assertTrue(sync.can_keep_snapshot(dt.datetime.now(dt.timezone.utc)))


if __name__ == "__main__":
    unittest.main()
