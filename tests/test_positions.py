import unittest
from unittest.mock import patch

from tests._support import IsolatedStateTestCase, csrf_headers, fresh_test_client, login


def manual_position(symbol: str, exchange: str = "NSE", **overrides) -> dict:
    position = {
        "tradingsymbol": symbol,
        "exchange": exchange,
        "quantity": 10,
        "average_price": 100,
        "last_price": 125,
        "notes": "outside Kite",
    }
    position.update(overrides)
    return position


class PositionsTests(IsolatedStateTestCase, unittest.TestCase):
    def test_manual_position_crud_preserves_exchange_identity(self):
        with fresh_test_client() as client:
            login(client)
            headers = csrf_headers(client)

            nse = client.post("/api/positions", json=manual_position("RELIANCE"), headers=headers)
            bse = client.post(
                "/api/positions",
                json=manual_position("RELIANCE", "BSE", quantity=4, average_price=200),
                headers=headers,
            )
            self.assertEqual(nse.status_code, 200, nse.text)
            self.assertEqual(bse.status_code, 200, bse.text)

            listed = client.get("/api/positions")
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertEqual(listed.json()["count"], 2)
            by_exchange = {
                row["exchange"]: row for row in listed.json()["positions"]
            }
            self.assertEqual(by_exchange["NSE"]["quantity"], 10)
            self.assertEqual(by_exchange["BSE"]["quantity"], 4)
            self.assertEqual(by_exchange["NSE"]["source"], "manual")
            self.assertEqual(by_exchange["BSE"]["source"], "manual")

            updated = client.put(
                "/api/positions/BSE/RELIANCE",
                json={"quantity": 7, "last_price": 220},
                headers=headers,
            )
            self.assertEqual(updated.status_code, 200, updated.text)
            self.assertEqual(updated.json()["position"]["exchange"], "BSE")
            self.assertEqual(updated.json()["position"]["quantity"], 7)

            deleted = client.delete("/api/positions/NSE/RELIANCE", headers=headers)
            self.assertEqual(deleted.status_code, 200, deleted.text)
            remaining = client.get("/api/positions").json()["positions"]
            self.assertEqual([(p["exchange"], p["quantity"]) for p in remaining], [("BSE", 7)])

    def test_invalid_manual_position_is_rejected_without_network_access(self):
        with fresh_test_client() as client:
            login(client)
            response = client.post(
                "/api/positions",
                json=manual_position("", quantity=0),
                headers=csrf_headers(client),
            )

        self.assertEqual(response.status_code, 400, response.text)

    def test_local_positions_feed_concentration_checks(self):
        from backend.concentration import get_open_positions, get_sector_allocation

        with fresh_test_client() as client:
            login(client)
            response = client.post(
                "/api/positions",
                json=manual_position("RELIANCE", quantity=2, last_price=150),
                headers=csrf_headers(client),
            )

        self.assertEqual(response.status_code, 200, response.text)
        local = [position for position in get_open_positions() if position["source"] == "local_position"]
        self.assertEqual(len(local), 1)
        self.assertEqual(local[0]["position_value"], 300)
        allocation = get_sector_allocation(total_capital=1000)
        self.assertEqual(allocation["total_allocated"], 300)

    def test_default_concentration_denominator_uses_local_portfolio_value(self):
        from backend.concentration import get_sector_allocation

        with fresh_test_client() as client:
            login(client)
            response = client.post(
                "/api/positions",
                json=manual_position("RELIANCE", quantity=2, last_price=150),
                headers=csrf_headers(client),
            )

        self.assertEqual(response.status_code, 200, response.text)
        allocation = get_sector_allocation()
        self.assertEqual(allocation["total_capital"], 300)
        self.assertEqual(allocation["total_allocated_pct"], 100.0)


if __name__ == "__main__":
    unittest.main()
