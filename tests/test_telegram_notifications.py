import unittest
import io
import urllib.error
from unittest.mock import patch

from tests._support import IsolatedStateTestCase, csrf_headers, fresh_test_client, login


class TelegramNotificationTests(IsolatedStateTestCase, unittest.TestCase):
    def test_telegram_status_masks_token_and_chat_id(self):
        from backend.notifications.telegram import get_telegram_status, save_telegram_settings

        save_telegram_settings("123456789:AATESTTOKEN", "987654321")
        status = get_telegram_status()

        self.assertTrue(status["configured"])
        self.assertTrue(status["enabled"])
        self.assertNotIn("AATESTTOKEN", str(status))
        self.assertNotIn("987654321", str(status))
        self.assertEqual(status["masked_chat_id"], "****")

    def test_portfolio_review_message_contains_summary_and_flags(self):
        from backend.notifications.telegram import build_portfolio_review_message

        review = {
            "review_date": "2026-07-09",
            "summary": {
                "total_current": 150000,
                "total_invested": 120000,
                "total_pnl": 30000,
                "total_pnl_pct": 25,
                "total_day_pnl": -1000,
                "day_pnl_pct": -0.66,
            },
            "insights": {
                "portfolio_status": "REVIEW_NEEDED",
                "plain_summary": "Portfolio is up 25.00% overall. 1 holding needs review.",
                "high_risk_holdings": [{
                    "tradingsymbol": "TCS",
                    "action": "REVIEW",
                    "pnl_pct": -16.5,
                    "allocation_pct": 12.4,
                    "reasons": ["Drawdown is -16.5%."],
                }],
                "concentration_warnings": ["RELIANCE is 24.0% of portfolio."],
            },
        }

        text = build_portfolio_review_message(
            review,
            app_url="https://frontend.example/equity-portfolio-analysis",
        )

        self.assertIn("<b>Equity Portfolio Review</b> - 2026-07-09", text)
        self.assertIn("<b>Status:</b> REVIEW_NEEDED", text)
        self.assertIn("<b>TCS</b>: REVIEW", text)
        self.assertIn("RELIANCE is 24.0% of portfolio", text)
        self.assertIn("https://frontend.example/equity-portfolio-analysis", text)

    def test_latest_review_send_route_uses_latest_review_public_seam(self):
        review = {
            "review_id": "abc123",
            "review_date": "2026-07-09",
            "holdings": [],
            "summary": {
                "total_current": 0,
                "total_invested": 0,
                "total_pnl": 0,
                "total_pnl_pct": 0,
            },
            "insights": {
                "portfolio_status": "EMPTY",
                "plain_summary": "No equity holdings found in Kite.",
            },
            "model_metadata": {"mode": "test"},
        }
        self.db.save_equity_portfolio_review(review)

        with (
            fresh_test_client() as client,
            patch(
                "backend.routers.equity_portfolio.send_html_message_with_optional_buttons",
                return_value={"ok": True, "result": {"message_id": 42}},
            ),
        ):
            login(client)
            response = client.post(
                "/api/equity-portfolio/reviews/latest/send-telegram",
                headers=csrf_headers(client),
            )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["review_id"], "abc123")
        self.assertEqual(response.json()["message_id"], 42)

    def test_html_send_falls_back_without_buttons_when_telegram_rejects_url(self):
        from backend.notifications.telegram import (
            TelegramSendError,
            send_html_message_with_optional_buttons,
        )

        with patch(
            "backend.notifications.telegram.send_html_message",
            side_effect=[
                TelegramSendError(
                    '{"ok":false,"description":"Bad Request: BUTTON_URL_INVALID"}'
                ),
                {"ok": True, "result": {"message_id": 9}},
            ],
        ) as send:
            result = send_html_message_with_optional_buttons(
                "<b>hello</b>",
                reply_markup={"inline_keyboard": [[{"text": "Open", "url": "http://bad"}]]},
            )

        self.assertEqual(result["result"]["message_id"], 9)
        self.assertIsNone(send.call_args_list[1].kwargs["reply_markup"])

    def test_real_telegram_button_error_is_classified_for_safe_fallback(self):
        from backend.notifications.telegram import send_html_message_with_optional_buttons

        provider_error = urllib.error.HTTPError(
            "https://api.telegram.org/bottoken/sendMessage",
            400,
            "Bad Request",
            {},
            io.BytesIO(b'{"ok":false,"description":"Bad Request: BUTTON_URL_INVALID"}'),
        )

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return b'{"ok":true,"result":{"message_id":10}}'

        with (
            patch("backend.notifications.telegram._settings", return_value=("token", "chat")),
            patch(
                "backend.notifications.telegram.urllib.request.urlopen",
                side_effect=[provider_error, Response()],
            ) as urlopen,
        ):
            result = send_html_message_with_optional_buttons(
                "<b>hello</b>",
                reply_markup={"inline_keyboard": [[{"text": "Open", "url": "http://bad"}]]},
            )

        self.assertEqual(result["result"]["message_id"], 10)
        self.assertEqual(urlopen.call_count, 2)

    def test_telegram_bot_auth_guard_commands_and_kill_switch(self):
        from backend.auto_sell import get_auto_sell_config, save_auto_sell_config
        from backend.db import get_setting
        from backend.notifications.telegram import save_telegram_settings
        from backend.notifications.telegram_bot import dispatch_telegram_command, poll_telegram_once

        save_telegram_settings("123456789:AATESTTOKEN", "987654321", enabled=True, commands_enabled=True)
        save_auto_sell_config({"enabled": True})
        self.assertTrue(get_auto_sell_config()["enabled"])

        # Unauthorized chat cannot trigger /kill or read portfolio
        self.assertIsNone(dispatch_telegram_command("/kill", "111111111"))
        self.assertTrue(get_auto_sell_config()["enabled"])

        # Authorized /kill pauses Auto-Sell immediately; /resume re-enables
        kill_msg = dispatch_telegram_command("/kill", "987654321")
        self.assertIn("EMERGENCY KILL TRIGGERED", kill_msg or "")
        self.assertFalse(get_auto_sell_config()["enabled"])

        resume_msg = dispatch_telegram_command("/resume", "987654321")
        self.assertIn("Bots Resumed", resume_msg or "")
        self.assertTrue(get_auto_sell_config()["enabled"])

        # Telemetry commands return structured HTML digests
        self.assertIn("AquaPro System Status", dispatch_telegram_command("/status", "987654321") or "")
        self.assertIn("Strategy Race vs NIFTY 50", dispatch_telegram_command("/leaderboard", "987654321") or "")
        self.assertIn("Portfolio", dispatch_telegram_command("/positions", "987654321") or "")
        self.assertIn("Strategy Race vs NIFTY 50", dispatch_telegram_command("/report", "987654321") or "")

        # Polling getUpdates filters unauthorized messages and advances offset cleanly
        updates_payload = [
            {"update_id": 100, "message": {"chat": {"id": "111111111"}, "text": "/kill"}},
            {"update_id": 101, "message": {"chat": {"id": "987654321"}, "text": "/status@aquapro_bot"}},
        ]
        with (
            patch("backend.notifications.telegram_bot._fetch_updates", return_value=updates_payload),
            patch("backend.notifications.telegram_bot.send_html_message") as send_mock,
        ):
            poll_res = poll_telegram_once()

        self.assertEqual(poll_res["status"], "ok")
        self.assertEqual(poll_res["processed"], 2)
        self.assertEqual(poll_res["replies_sent"], 1)
        self.assertTrue(get_auto_sell_config()["enabled"])
        self.assertEqual(get_setting("telegram_last_update_id"), "101")
        self.assertEqual(send_mock.call_count, 1)

    def test_telegram_405pm_daily_report_and_watchdog_alarm(self):
        from datetime import datetime
        from backend.auto_sell import save_auto_sell_config
        from backend.notifications.telegram import save_telegram_settings
        from backend.notifications.telegram_bot import (
            check_background_workers_watchdog,
            maybe_send_daily_405pm_report,
        )
        from tradingagents.utils.market_calendar import IST

        save_telegram_settings("123456789:AATESTTOKEN", "987654321", enabled=True, commands_enabled=True)

        before_close = datetime(2026, 12, 18, 15, 30, 0, tzinfo=IST)
        after_close = datetime(2026, 12, 18, 16, 6, 0, tzinfo=IST)

        with patch("backend.notifications.telegram_bot.send_html_message") as send_mock:
            r1 = maybe_send_daily_405pm_report(now_ist=before_close)
            self.assertEqual(r1["status"], "before_405pm")
            self.assertEqual(send_mock.call_count, 0)

            r2 = maybe_send_daily_405pm_report(now_ist=after_close)
            self.assertEqual(r2["status"], "sent")
            self.assertEqual(send_mock.call_count, 1)

            # Idempotent same trading day
            r3 = maybe_send_daily_405pm_report(now_ist=after_close)
            self.assertEqual(r3["status"], "already_sent_today")
            self.assertEqual(send_mock.call_count, 1)

        # Watchdog detects an enabled Auto-Sell loop with dead thread and sends alarm
        save_auto_sell_config({"enabled": True})
        with (
            patch("backend.notifications.telegram_bot.send_html_message") as alarm_mock,
            patch("backend.notifications.telegram_bot._LAST_WATCHDOG_ALERT_AT", 0.0),
        ):
            dead = check_background_workers_watchdog()
        self.assertIn("Auto-Sell Scheduler", dead)
        self.assertEqual(alarm_mock.call_count, 1)
        self.assertIn("Watchdog Alarm", alarm_mock.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
