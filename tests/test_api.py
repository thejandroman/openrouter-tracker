"""Tests for the OpenRouter API client helpers."""
from __future__ import annotations

import unittest
from unittest import mock

from openrouter_tracker import api


class FetchKeysTests(unittest.TestCase):
    def test_returns_key_list(self) -> None:
        payload = {"data": [{"name": "openwork", "limit": 10}, {"name": "pi", "limit": None}]}
        with mock.patch.object(api, "_fetch_json", return_value=payload) as fetch:
            rows = api.fetch_keys()
        fetch.assert_called_once_with("/api/v1/keys", optional=True)
        self.assertEqual([row["name"] for row in rows], ["openwork", "pi"])

    def test_empty_data_list_is_returned_as_empty_list(self) -> None:
        with mock.patch.object(api, "_fetch_json", return_value={"data": []}):
            self.assertEqual(api.fetch_keys(), [])

    def test_error_payload_returns_none(self) -> None:
        with mock.patch.object(api, "_fetch_json", return_value={"error": "HTTP 403: Forbidden"}):
            self.assertIsNone(api.fetch_keys())

    def test_fetch_or_credential_error_returns_none(self) -> None:
        with mock.patch.object(api, "_fetch_json", side_effect=api.FetchError("down")):
            self.assertIsNone(api.fetch_keys())
        with mock.patch.object(api, "_fetch_json", side_effect=api.CredentialError("locked")):
            self.assertIsNone(api.fetch_keys())


if __name__ == "__main__":
    unittest.main()
