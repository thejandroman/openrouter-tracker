"""Tests for the OpenRouter API client helpers."""
from __future__ import annotations

import io
import json
import unittest
import urllib.error
from unittest import mock

from openrouter_tracker import api


def _http_error(code: int, msg: str) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://x", code, msg, {}, io.BytesIO(b""))


class FakeResponse:
    def __init__(self, payload) -> None:
        self._data = json.dumps(payload).encode()

    def read(self) -> bytes:
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *args) -> bool:
        return False


class FetchJsonTests(unittest.TestCase):
    def test_sets_auth_header_and_returns_json(self) -> None:
        response = FakeResponse({"data": {"limit": 5}})
        with mock.patch.object(api, "get_api_key", return_value="test-key"), \
                mock.patch.object(api.urllib.request, "urlopen", return_value=response) as urlopen:
            result = api._fetch_json("/api/v1/key")
        self.assertEqual(result, {"data": {"limit": 5}})
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, f"{api.OPENROUTER_BASE_URL}/api/v1/key")
        self.assertEqual(dict(request.header_items())["Authorization"], "Bearer test-key")
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 15)

    def test_optional_403_returns_error_marker(self) -> None:
        error = _http_error(403, "Forbidden")
        self.addCleanup(error.close)
        with mock.patch.object(api, "get_api_key", return_value="k"), \
                mock.patch.object(api.urllib.request, "urlopen", side_effect=error):
            result = api._fetch_json("/api/v1/credits", optional=True)
        self.assertEqual(result, {"error": "HTTP 403: Forbidden"})

    def test_401_on_required_endpoint_clears_cached_key_and_raises(self) -> None:
        error = _http_error(401, "Unauthorized")
        self.addCleanup(error.close)
        with mock.patch.object(api, "get_api_key", return_value="k"), \
                mock.patch.object(api, "clear_cached_key") as clear, \
                mock.patch.object(api.urllib.request, "urlopen", side_effect=error):
            with self.assertRaises(api.FetchError) as ctx:
                api._fetch_json("/api/v1/key")
        clear.assert_called_once_with()
        self.assertIn("HTTP 401", str(ctx.exception))

    def test_403_on_required_endpoint_raises_without_clearing_key(self) -> None:
        error = _http_error(403, "Forbidden")
        self.addCleanup(error.close)
        with mock.patch.object(api, "get_api_key", return_value="k"), \
                mock.patch.object(api, "clear_cached_key") as clear, \
                mock.patch.object(api.urllib.request, "urlopen", side_effect=error):
            with self.assertRaises(api.FetchError) as ctx:
                api._fetch_json("/api/v1/key")
        clear.assert_not_called()
        self.assertIn("HTTP 403", str(ctx.exception))

    def test_network_error_wrapped_as_fetch_error(self) -> None:
        with mock.patch.object(api, "get_api_key", return_value="k"), \
                mock.patch.object(api.urllib.request, "urlopen", side_effect=TimeoutError("timed out")):
            with self.assertRaises(api.FetchError) as ctx:
                api._fetch_json("/api/v1/key")
        self.assertEqual(str(ctx.exception), "timed out")
        with mock.patch.object(api, "get_api_key", return_value="k"), \
                mock.patch.object(api.urllib.request, "urlopen", side_effect=ValueError()):
            with self.assertRaises(api.FetchError) as ctx:
                api._fetch_json("/api/v1/key")
        self.assertEqual(str(ctx.exception), "ValueError")

    def test_credential_error_propagates_without_request(self) -> None:
        with mock.patch.object(
            api, "get_api_key", side_effect=api.CredentialError("no key")
        ), mock.patch.object(api.urllib.request, "urlopen") as urlopen:
            with self.assertRaises(api.CredentialError):
                api._fetch_json("/api/v1/key")
        urlopen.assert_not_called()


class FetchUsageTests(unittest.TestCase):
    def test_returns_key_and_credits(self) -> None:
        def fake(path, optional=False):
            if path == "/api/v1/key":
                return {"data": {"limit": 5}}
            if path == "/api/v1/credits":
                return {"data": {"total_credits": 10, "total_usage": 1}}
            raise AssertionError(path)

        with mock.patch.object(api, "_fetch_json", side_effect=fake):
            usage = api.fetch_usage()
        self.assertEqual(usage["key"], {"data": {"limit": 5}})
        self.assertEqual(usage["credits"], {"data": {"total_credits": 10, "total_usage": 1}})

    def test_keeps_key_when_credits_request_fails(self) -> None:
        def fake(path, optional=False):
            if path == "/api/v1/key":
                return {"data": {"limit": 5}}
            raise api.FetchError("HTTP 500: boom")

        with mock.patch.object(api, "_fetch_json", side_effect=fake):
            usage = api.fetch_usage()
        self.assertEqual(usage["key"], {"data": {"limit": 5}})
        self.assertIsNone(usage["credits"])


class FetchKeysTests(unittest.TestCase):
    def test_returns_key_list(self) -> None:
        payload = {"data": [{"name": "openwork", "limit": 10}, {"name": "pi", "limit": None}]}
        with mock.patch.object(api, "_fetch_json", return_value=payload) as fetch:
            rows = api.fetch_keys()
        fetch.assert_called_once_with("/api/v1/keys", optional=True)
        self.assertEqual([row["name"] for row in rows], ["openwork", "pi"])

    def test_accepts_top_level_list_response(self) -> None:
        with mock.patch.object(api, "_fetch_json", return_value=[{"name": "a"}, "junk"]):
            self.assertEqual(api.fetch_keys(), [{"name": "a"}])

    def test_empty_data_list_is_returned_as_empty_list(self) -> None:
        with mock.patch.object(api, "_fetch_json", return_value={"data": []}):
            self.assertEqual(api.fetch_keys(), [])

    def test_error_payload_returns_none(self) -> None:
        with mock.patch.object(api, "_fetch_json", return_value={"error": "HTTP 403: Forbidden"}):
            self.assertIsNone(api.fetch_keys())

    def test_non_list_data_returns_none(self) -> None:
        with mock.patch.object(api, "_fetch_json", return_value={"data": {"nope": 1}}):
            self.assertIsNone(api.fetch_keys())

    def test_fetch_or_credential_error_returns_none(self) -> None:
        with mock.patch.object(api, "_fetch_json", side_effect=api.FetchError("down")):
            self.assertIsNone(api.fetch_keys())
        with mock.patch.object(api, "_fetch_json", side_effect=api.CredentialError("locked")):
            self.assertIsNone(api.fetch_keys())


class FetchActivityTests(unittest.TestCase):
    def test_returns_rows(self) -> None:
        payload = {"data": [{"date": "2026-12-21 00:00:00", "model": "m", "usage": 1}]}
        with mock.patch.object(api, "_fetch_json", return_value=payload) as fetch:
            rows = api.fetch_activity()
        fetch.assert_called_once_with("/api/v1/activity", optional=True)
        self.assertEqual(rows, payload["data"])

    def test_top_level_list_response_is_returned(self) -> None:
        with mock.patch.object(api, "_fetch_json", return_value=[{"model": "m"}]):
            self.assertEqual(api.fetch_activity(), [{"model": "m"}])

    def test_no_access_returns_empty_list(self) -> None:
        with mock.patch.object(api, "_fetch_json", return_value={"error": "HTTP 403: Forbidden"}):
            self.assertEqual(api.fetch_activity(), [])

    def test_request_failures_return_none(self) -> None:
        with mock.patch.object(api, "_fetch_json", side_effect=api.FetchError("down")):
            self.assertIsNone(api.fetch_activity())
        with mock.patch.object(api, "_fetch_json", side_effect=api.CredentialError("locked")):
            self.assertIsNone(api.fetch_activity())


if __name__ == "__main__":
    unittest.main()
