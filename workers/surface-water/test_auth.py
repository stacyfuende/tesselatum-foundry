from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app import require_worker_secret


class WorkerAuthenticationTests(unittest.TestCase):
    def test_missing_configuration_fails_closed(self) -> None:
        with patch("app.WORKER_SHARED_SECRET", ""):
            with self.assertRaises(HTTPException) as raised:
                require_worker_secret("Bearer any-value")
        self.assertEqual(raised.exception.status_code, 503)

    def test_missing_authorization_is_rejected(self) -> None:
        with patch("app.WORKER_SHARED_SECRET", "test-secret"):
            with self.assertRaises(HTTPException) as raised:
                require_worker_secret(None)
        self.assertEqual(raised.exception.status_code, 401)

    def test_wrong_scheme_is_rejected(self) -> None:
        with patch("app.WORKER_SHARED_SECRET", "test-secret"):
            with self.assertRaises(HTTPException) as raised:
                require_worker_secret("Basic test-secret")
        self.assertEqual(raised.exception.status_code, 401)

    def test_wrong_secret_is_rejected(self) -> None:
        with patch("app.WORKER_SHARED_SECRET", "test-secret"):
            with self.assertRaises(HTTPException) as raised:
                require_worker_secret("Bearer wrong-secret")
        self.assertEqual(raised.exception.status_code, 401)

    def test_correct_secret_is_accepted(self) -> None:
        with patch("app.WORKER_SHARED_SECRET", "test-secret"):
            self.assertIsNone(require_worker_secret("Bearer test-secret"))


if __name__ == "__main__":
    unittest.main()
