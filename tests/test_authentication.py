import os
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from starlette.websockets import WebSocketDisconnect

from tests._support import (
    AUTH_LOGIN_PATH,
    AUTH_SECRET,
    AUTH_USERNAME,
    CSRF_COOKIE,
    SESSION_COOKIE,
    IsolatedStateTestCase,
    csrf_headers,
    fresh_test_client,
    login,
)


class AuthenticationTests(IsolatedStateTestCase, unittest.TestCase):
    def test_health_is_available_without_credentials(self):
        with fresh_test_client() as client:
            response = client.get("/api/health")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "ok")

    def test_cors_preflight_is_available_without_credentials(self):
        with fresh_test_client() as client:
            for origin in ("http://localhost:3000", "http://127.0.0.1:3000"):
                response = client.options(
                    "/api/settings/api-keys",
                    headers={
                        "Origin": origin,
                        "Access-Control-Request-Method": "GET",
                        "Access-Control-Request-Headers": "content-type",
                    },
                )

                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers.get("access-control-allow-origin"), origin)

    def test_local_mode_with_a_secret_still_requires_authentication(self):
        with fresh_test_client() as client:
            status = client.get("/api/auth/status")
            response = client.get("/api/settings/api-keys")

        self.assertFalse(status.json()["authenticated"])
        self.assertIn(response.status_code, (401, 403))

    def test_local_mode_without_a_secret_leaves_the_app_open(self):
        from fastapi.testclient import TestClient
        from backend.app import app

        with patch.dict(os.environ, {
            "TRADINGAGENTS_AUTH_MODE": "local",
            "TRADINGAGENTS_ENV": "local",
            "TRADINGAGENTS_AUTH_SECRET": "",
            "TRADINGAGENTS_AUTH_PASSWORD": "",
            "TRADINGAGENTS_AUTH_USERNAME": "",
            "TRADINGAGENTS_LOCAL_AUTH_SECRET": "",
            "FRONTEND_URL": "http://localhost:3000",
        }):
            # Open mode only answers to loopback Host headers (DNS-rebinding
            # defense), so talk to it the way a local browser does.
            with TestClient(app, base_url="http://localhost:8000") as client:
                status = client.get("/api/auth/status")
                protected = client.get("/api/settings/api-keys")
                write = client.post(
                    "/api/positions",
                    json={
                        "tradingsymbol": "OPENMODE",
                        "quantity": 1,
                        "average_price": 100,
                    },
                )
                # websocket_connect ignores base_url, so pass the full local URL.
                with client.websocket_connect("ws://localhost:8000/api/analysis/ws/open-mode") as websocket:
                    websocket.close()

        self.assertEqual(status.status_code, 200, status.text)
        self.assertEqual(status.json(), {"authenticated": True, "csrf_token": None})
        self.assertEqual(protected.status_code, 200, protected.text)
        self.assertEqual(write.status_code, 200, write.text)

    def test_invalid_credentials_are_rejected(self):
        with fresh_test_client() as client:
            response = client.post(
                AUTH_LOGIN_PATH,
                json={"username": AUTH_USERNAME, "password": "wrong-secret"},
            )

        self.assertIn(response.status_code, (401, 403))
        self.assertNotIn(SESSION_COOKIE, client.cookies)

    def test_valid_login_issues_http_only_session_and_csrf_cookies(self):
        with fresh_test_client() as client:
            response = client.post(
                AUTH_LOGIN_PATH,
                json={"username": AUTH_USERNAME, "password": AUTH_SECRET},
            )
            status = client.get("/api/auth/status")

        self.assertIn(response.status_code, (200, 201), response.text)
        self.assertIn(SESSION_COOKIE, client.cookies)
        self.assertIn(CSRF_COOKIE, client.cookies)
        set_cookie = response.headers.get("set-cookie", "").lower()
        self.assertIn(f"{SESSION_COOKIE}=", set_cookie)
        self.assertIn("httponly", set_cookie)
        self.assertIn("samesite=lax", set_cookie)
        self.assertNotIn(AUTH_SECRET.lower(), response.text.lower())
        self.assertEqual(status.status_code, 200, status.text)
        self.assertTrue(status.json()["authenticated"])
        self.assertEqual(status.json()["csrf_token"], client.cookies.get(CSRF_COOKIE))

    def test_logout_revokes_a_copied_session_cookie(self):
        with fresh_test_client() as client:
            login(client)
            copied_session = client.cookies.get(SESSION_COOKIE)
            logout = client.post("/api/auth/logout", headers=csrf_headers(client))
            client.cookies.clear()
            client.cookies.set(SESSION_COOKIE, copied_session)
            replay = client.get("/api/settings/api-keys")

        self.assertEqual(logout.status_code, 200, logout.text)
        self.assertEqual(replay.status_code, 401, replay.text)

    def test_authenticated_get_works_but_state_change_requires_csrf(self):
        with fresh_test_client() as client:
            login(client)
            read_response = client.get("/api/settings/api-keys")
            missing_csrf = client.post("/api/signal-performance/reset")
            invalid_csrf = client.post(
                "/api/signal-performance/reset", headers={"X-CSRF-Token": "not-the-cookie"}
            )
            valid_csrf = client.post("/api/signal-performance/reset", headers=csrf_headers(client))

        self.assertNotIn(read_response.status_code, (401, 403), read_response.text)
        self.assertIn(missing_csrf.status_code, (401, 403))
        self.assertIn(invalid_csrf.status_code, (401, 403))
        self.assertNotIn(valid_csrf.status_code, (401, 403), valid_csrf.text)

    def test_every_openapi_api_route_except_health_and_login_requires_authentication(self):
        from backend.app import app

        api_paths = app.openapi()["paths"]
        exempt = {"/api/health", AUTH_LOGIN_PATH, "/api/auth/status"}

        with fresh_test_client() as client:
            for path, operations in api_paths.items():
                if not path.startswith("/api/") or path in exempt:
                    continue
                concrete = path
                for parameter in (
                    "ticker", "task_id", "backtest_id", "id", "review_id",
                    "name", "symbol", "exchange", "provider", "index",
                ):
                    concrete = concrete.replace("{" + parameter + "}", "test")
                for method in operations:
                    if method not in {"get", "post", "put", "patch", "delete"}:
                        continue
                    response = client.request(method.upper(), concrete)
                    self.assertIn(
                        response.status_code,
                        (401, 403),
                        f"{method.upper()} {path} was not centrally protected: "
                        f"{response.status_code} {response.text[:200]}",
                    )

    def test_authentication_configuration_fails_closed_in_public_mode(self):
        code = """
from fastapi.testclient import TestClient
from backend.app import app
with TestClient(app) as client:
    assert client.get('/api/health').status_code == 200
    assert client.get('/api/auth/status').json()['authenticated'] is False
    assert client.get('/api/settings/api-keys').status_code in (401, 403)
"""
        env = os.environ.copy()
        env.update({
            "TRADINGAGENTS_ENV": "public",
            "TRADINGAGENTS_AUTH_SECRET": "",
            "TRADINGAGENTS_AUTH_PASSWORD": "",
            "TRADINGAGENTS_AUTH_USERNAME": "",
            "FRONTEND_URL": "https://portfolio.example",
            "TRADINGAGENTS_HOME": self.home.name,
            "TRADINGAGENTS_DB_PATH": self.db_path,
        })
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=os.getcwd(),
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_public_mode_requires_an_https_frontend_url(self):
        from backend.auth import frontend_url

        with patch.dict(os.environ, {
            "TRADINGAGENTS_AUTH_MODE": "public",
            "TRADINGAGENTS_ENV": "public",
            "FRONTEND_URL": "http://portfolio.example",
        }):
            with self.assertRaises(ValueError):
                frontend_url()

    def test_public_mode_rejects_a_cookie_forged_with_an_empty_secret(self):
        import base64
        import hashlib
        import hmac
        import time
        from fastapi.testclient import TestClient
        from backend.app import app

        payload = f"{int(time.time())}.forged".encode("ascii")
        encode = lambda value: base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")
        signature = hmac.new(b"", payload, hashlib.sha256).digest()
        forged_cookie = f"{encode(payload)}.{encode(signature)}"
        with patch.dict(os.environ, {
            "TRADINGAGENTS_AUTH_MODE": "public",
            "TRADINGAGENTS_ENV": "public",
            "TRADINGAGENTS_AUTH_SECRET": "",
            "TRADINGAGENTS_AUTH_PASSWORD": "",
            "TRADINGAGENTS_AUTH_USERNAME": "",
            "FRONTEND_URL": "https://portfolio.example",
        }):
            with TestClient(app) as client:
                client.cookies.set(SESSION_COOKIE, forged_cookie)
                response = client.get("/api/settings/api-keys")

        self.assertEqual(response.status_code, 401)

    def test_public_mode_requires_the_configured_username_with_password(self):
        from fastapi.testclient import TestClient
        from backend.app import app

        with patch.dict(os.environ, {
            "TRADINGAGENTS_AUTH_MODE": "public",
            "TRADINGAGENTS_ENV": "public",
            "TRADINGAGENTS_AUTH_SECRET": "",
            "TRADINGAGENTS_AUTH_PASSWORD": "public-password",
            "TRADINGAGENTS_AUTH_USERNAME": "public-user",
            "FRONTEND_URL": "https://portfolio.example",
        }):
            with TestClient(app) as client:
                valid = client.post(
                    AUTH_LOGIN_PATH,
                    json={"username": "public-user", "password": "public-password"},
                )
                client.cookies.clear()
                missing_username = client.post(
                    AUTH_LOGIN_PATH,
                    json={"secret": "public-password"},
                )

        self.assertEqual(valid.status_code, 200, valid.text)
        self.assertEqual(missing_username.status_code, 401, missing_username.text)

    def test_public_mode_rejects_secret_only_login_when_username_is_unconfigured(self):
        from fastapi.testclient import TestClient
        from backend.app import app

        with patch.dict(os.environ, {
            "TRADINGAGENTS_AUTH_MODE": "public",
            "TRADINGAGENTS_ENV": "public",
            "TRADINGAGENTS_AUTH_SECRET": "",
            "TRADINGAGENTS_AUTH_PASSWORD": "public-password",
            "TRADINGAGENTS_AUTH_USERNAME": "",
            "FRONTEND_URL": "https://portfolio.example",
        }):
            with TestClient(app) as client:
                response = client.post(AUTH_LOGIN_PATH, json={"secret": "public-password"})

        self.assertEqual(response.status_code, 401, response.text)


class WebSocketAuthenticationTests(IsolatedStateTestCase, unittest.TestCase):
    def test_analysis_and_backtest_websockets_reject_before_accept_without_credentials(self):
        from starlette.websockets import WebSocketDisconnect

        with fresh_test_client() as client:
            for path in ("/api/analysis/ws/task-1",):
                with self.assertRaises((WebSocketDisconnect, RuntimeError)) as raised:
                    with client.websocket_connect(path):
                        self.fail(f"unauthenticated websocket was accepted: {path}")
                if isinstance(raised.exception, WebSocketDisconnect):
                    self.assertIn(raised.exception.code, (1008, 4401, 4403))

    def test_authenticated_websocket_rejects_foreign_origin(self):
        with fresh_test_client() as client:
            login(client)
            with self.assertRaises((WebSocketDisconnect, RuntimeError)) as raised:
                with client.websocket_connect(
                    "/api/analysis/ws/task-1",
                    headers={"Origin": "https://attacker.example"},
                ):
                    self.fail("websocket with a foreign origin was accepted")

        if isinstance(raised.exception, WebSocketDisconnect):
            self.assertIn(raised.exception.code, (1008, 4403))


if __name__ == "__main__":
    unittest.main()
