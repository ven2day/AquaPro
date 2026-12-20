"""Unit and API tests for read-only Zerodha Kite Connect v3 integration."""

from __future__ import annotations

import hashlib
import unittest
from unittest.mock import MagicMock, patch

from tests._support import IsolatedStateTestCase, csrf_headers, fresh_test_client, login


class KiteV3Tests(IsolatedStateTestCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        import os

        os.environ["KITE_API_KEY"] = "kite_key_123456"
        os.environ["KITE_API_SECRET"] = "kite_secret_abcdef"
        os.environ["ZERODHA_CLIENT_ID"] = "AB1234"

        from backend.brokers.kite_config import clear_kite_token_verification_cache

        clear_kite_token_verification_cache()

    def test_kite_config_and_masked_status(self):
        from backend.brokers.kite_config import get_kite_status, load_kite_config

        cfg = load_kite_config()
        self.assertEqual(cfg.api_key, "kite_key_123456")
        self.assertEqual(cfg.api_secret, "kite_secret_abcdef")
        self.assertEqual(cfg.user_id, "AB1234")

        st = get_kite_status(verify=False)
        self.assertTrue(st["configured"])
        self.assertTrue(st["has_api_key"])
        self.assertTrue(st["has_api_secret"])
        self.assertTrue(st["has_client_id"])
        self.assertFalse(st["token_active"])
        self.assertTrue(st["read_only"])
        self.assertNotIn("kite_secret_abcdef", str(st))
        self.assertNotIn("kite_key_123456", str(st))

    def test_extract_request_token_variants(self):
        from backend.brokers.kite import extract_request_token

        self.assertEqual(extract_request_token("req_tok_1"), "req_tok_1")
        self.assertEqual(
            extract_request_token(
                "https://nse.ventoday.com/api/kite/callback?action=login&type=login&status=success&request_token=req_tok_url"
            ),
            "req_tok_url",
        )
        self.assertEqual(
            extract_request_token("?request_token=req_tok_qs&status=success"),
            "req_tok_qs",
        )

    def test_exchange_request_token_checksum_and_client_id_guard(self):
        import asyncio
        from unittest.mock import AsyncMock

        from backend.brokers.kite import KiteAuthError, exchange_kite_request_token
        from backend.brokers.kite_config import load_kite_config

        expected_checksum = hashlib.sha256(
            b"kite_key_123456req_tok_999kite_secret_abcdef"
        ).hexdigest()

        mismatch_resp = MagicMock()
        mismatch_resp.status_code = 200
        mismatch_resp.json.return_value = {
            "status": "success",
            "data": {
                "user_id": "ZZ9999",
                "user_name": "Wrong User",
                "access_token": "bad_acc_tok",
            },
        }
        mock_http = MagicMock()
        mock_http.post = AsyncMock(return_value=mismatch_resp)
        with patch("backend.brokers.kite.get_kite_http_client", return_value=mock_http):
            with self.assertRaises(KiteAuthError):
                asyncio.run(exchange_kite_request_token("req_tok_999"))
        self.assertEqual(load_kite_config().access_token, "")

        ok_resp = MagicMock()
        ok_resp.status_code = 200
        ok_resp.json.return_value = {
            "status": "success",
            "data": {
                "user_id": "AB1234",
                "user_name": "Aqua Trader",
                "access_token": "daily_kite_access_token_xyz",
            },
        }
        mock_http.post = AsyncMock(return_value=ok_resp)
        with patch("backend.brokers.kite.get_kite_http_client", return_value=mock_http):
            res = asyncio.run(
                exchange_kite_request_token(
                    "https://nse.ventoday.com/api/kite/callback?status=success&request_token=req_tok_999"
                )
            )
            self.assertEqual(res["status"], "authenticated")
            self.assertTrue(res["kite"]["token_active"])
            self.assertEqual(res["kite"]["user_name"], "Aqua Trader")
            self.assertEqual(mock_http.post.call_args.kwargs["data"]["checksum"], expected_checksum)
            self.assertEqual(mock_http.post.call_args.kwargs["headers"]["X-Kite-Version"], "3")
            self.assertNotIn("daily_kite_access_token_xyz", str(res))

        self.assertEqual(load_kite_config().access_token, "daily_kite_access_token_xyz")

    def test_sync_positions_from_kite_preserves_manual_rows(self):
        from unittest.mock import AsyncMock
        from backend.brokers.kite_config import save_kite_credentials
        from backend.positions import get_positions_view, save_manual_position, sync_positions_from_kite

        save_manual_position(
            {
                "tradingsymbol": "RELIANCE",
                "exchange": "NSE",
                "quantity": 10,
                "average_price": 2500,
                "last_price": 2600,
                "notes": "manual core holding",
            }
        )
        save_kite_credentials(access_token="active_kite_token")

        holdings_resp_1 = MagicMock()
        holdings_resp_1.status_code = 200
        holdings_resp_1.json.return_value = {
            "status": "success",
            "data": [
                {
                    "tradingsymbol": "RELIANCE",
                    "exchange": "NSE",
                    "isin": "INE002A01018",
                    "product": "CNC",
                    "quantity": 3,
                    "t1_quantity": 0,
                    "average_price": 2400,
                    "last_price": 2600,
                    "close_price": 2580,
                    "day_change": 20,
                    "day_change_percentage": 0.78,
                },
                {
                    "tradingsymbol": "TCS",
                    "exchange": "NSE",
                    "isin": "INE467B01029",
                    "product": "CNC",
                    "quantity": 5,
                    "t1_quantity": 2,
                    "average_price": 3800,
                    "last_price": 4000,
                    "close_price": 3950,
                    "day_change": 50,
                    "day_change_percentage": 1.27,
                },
            ],
        }

        mock_http = MagicMock()
        mock_http.get = AsyncMock(return_value=holdings_resp_1)
        with patch("backend.brokers.kite.get_kite_http_client", return_value=mock_http):
            sync_res = sync_positions_from_kite()
            self.assertEqual(sync_res["status"], "synced")
            self.assertEqual(sync_res["broker"], "kite")
            self.assertEqual(sync_res["stats"]["skipped_manual"], 1)

        view1 = get_positions_view()
        self.assertEqual(view1["source_mode"], "mixed")
        self.assertEqual(view1["summary"]["manual_count"], 1)
        self.assertEqual(view1["summary"]["kite_count"], 1)
        self.assertIsNotNone(view1["kite_last_sync"])
        by_sym = {p["tradingsymbol"]: p for p in view1["positions"]}
        self.assertEqual(by_sym["RELIANCE"]["source"], "manual")
        self.assertEqual(by_sym["RELIANCE"]["quantity"], 10)
        self.assertEqual(by_sym["TCS"]["source"], "kite")
        self.assertEqual(by_sym["TCS"]["quantity"], 7)

        holdings_resp_2 = MagicMock()
        holdings_resp_2.status_code = 200
        holdings_resp_2.json.return_value = {
            "status": "success",
            "data": [
                {
                    "tradingsymbol": "INFY",
                    "exchange": "NSE",
                    "quantity": 4,
                    "t1_quantity": 0,
                    "average_price": 1500,
                    "last_price": 1600,
                    "close_price": 1590,
                }
            ],
        }
        mock_http.get = AsyncMock(return_value=holdings_resp_2)
        with patch("backend.brokers.kite.get_kite_http_client", return_value=mock_http):
            sync_positions_from_kite()

        view2 = get_positions_view()
        syms2 = {(p["tradingsymbol"], p["source"]) for p in view2["positions"]}
        self.assertEqual(syms2, {("RELIANCE", "manual"), ("INFY", "kite")})

    def test_kite_fastapi_endpoints_and_oauth_callback(self):
        from unittest.mock import AsyncMock

        with fresh_test_client() as client:
            login(client)
            headers = csrf_headers(client)

            st = client.get("/api/kite/status")
            self.assertEqual(st.status_code, 200, st.text)
            self.assertTrue(st.json()["configured"])
            self.assertTrue(st.json()["read_only"])

            login_res = client.get("/api/kite/login-url")
            self.assertEqual(login_res.status_code, 200, login_res.text)
            self.assertIn("kite.zerodha.com/connect/login?v=3&api_key=kite_key_123456", login_res.json()["login_url"])

            cred_res = client.post(
                "/api/kite/credentials",
                json={"user_id": "ab1234"},
                headers=headers,
            )
            self.assertEqual(cred_res.status_code, 200, cred_res.text)
            self.assertEqual(cred_res.json()["status"], "saved")

            token_resp = MagicMock()
            token_resp.status_code = 200
            token_resp.json.return_value = {
                "status": "success",
                "data": {"user_id": "AB1234", "user_name": "Kite Tester", "access_token": "tok_api_123"},
            }
            mock_http = MagicMock()
            mock_http.post = AsyncMock(return_value=token_resp)
            with patch("backend.brokers.kite.get_kite_http_client", return_value=mock_http):
                sess_res = client.post(
                    "/api/kite/session",
                    json={"request_token": "req_123"},
                    headers=headers,
                )
                self.assertEqual(sess_res.status_code, 200, sess_res.text)
                self.assertTrue(sess_res.json()["kite"]["token_active"])

            with patch("backend.brokers.kite.get_kite_http_client", return_value=mock_http):
                cb_ok = client.get(
                    "/api/kite/callback?status=success&request_token=req_cb_1",
                    follow_redirects=False,
                )
                self.assertEqual(cb_ok.status_code, 302)
                self.assertIn("kite=connected", cb_ok.headers["location"])

            cb_cancel = client.get("/api/kite/callback?status=cancelled", follow_redirects=False)
            self.assertEqual(cb_cancel.status_code, 302)
            self.assertIn("kite_error=", cb_cancel.headers["location"])

            holdings_resp = MagicMock()
            holdings_resp.status_code = 200
            holdings_resp.json.return_value = {
                "status": "success",
                "data": [
                    {
                        "tradingsymbol": "HDFCBANK",
                        "exchange": "NSE",
                        "quantity": 6,
                        "t1_quantity": 0,
                        "average_price": 1600,
                        "last_price": 1700,
                        "close_price": 1690,
                    }
                ],
            }
            mock_http.get = AsyncMock(return_value=holdings_resp)
            with patch("backend.brokers.kite.get_kite_http_client", return_value=mock_http):
                sync_res = client.post("/api/kite/positions/sync", json={}, headers=headers)
                self.assertEqual(sync_res.status_code, 200, sync_res.text)
                self.assertEqual(sync_res.json()["synced_count"], 1)

            mock_http.delete = AsyncMock(return_value=MagicMock(status_code=200))
            with patch("backend.brokers.kite.get_kite_http_client", return_value=mock_http):
                del_res = client.delete("/api/kite/session", headers=headers)
                self.assertEqual(del_res.status_code, 200, del_res.text)
                self.assertFalse(del_res.json()["kite"]["token_active"])

    def test_auto_refresh_portfolio_updates_kite_prices_without_kite_login(self):
        import pandas as pd
        from backend.db import upsert_position
        from backend.positions import auto_refresh_portfolio, get_positions_view

        # Seed a stored Kite holding WITHOUT an active Kite access_token (token expired at 6 AM)
        upsert_position(
            {
                "tradingsymbol": "TCS",
                "exchange": "NSE",
                "product": "CNC",
                "quantity": 5,
                "t1_quantity": 0,
                "average_price": 3500.0,
                "last_price": 3500.0,
                "close_price": 3500.0,
                "invested_value": 17500.0,
                "current_value": 17500.0,
                "pnl": 0.0,
                "pnl_pct": 0.0,
                "day_change": 0.0,
                "day_change_pct": 0.0,
                "source": "kite",
            }
        )

        mock_df = pd.DataFrame({"Close": [3600.0, 3780.0]})
        with patch("backend.market_cache.prefetch_histories", return_value={"TCS.NS": mock_df}), patch(
            "backend.brokers.dhan.dhan_ready", return_value=False
        ):
            res = auto_refresh_portfolio(force_prices=True)
            self.assertEqual(res["prices_updated"], 1)
            self.assertFalse(res["kite_synced"])

        pos = get_positions_view()["positions"][0]
        self.assertEqual(pos["last_price"], 3780.0)
        self.assertEqual(pos["day_change"], 180.0)
        self.assertEqual(pos["day_change_pct"], 5.0)
        self.assertEqual(pos["current_value"], 18900.0)
        self.assertEqual(pos["pnl"], 1400.0)

        with fresh_test_client() as client:
            login(client)
            headers = csrf_headers(client)
            with patch("backend.market_cache.prefetch_histories", return_value={"TCS.NS": mock_df}), patch(
                "backend.brokers.dhan.dhan_ready", return_value=False
            ):
                r = client.post("/api/positions/refresh-prices", json={}, headers=headers)
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(r.json()["prices_updated"], 1)


if __name__ == "__main__":
    unittest.main()
