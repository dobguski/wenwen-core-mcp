"""最小商业闭环的离线单测：Web 口令生命周期、时区、XFF。

运行：
    python tests/test_commercial_mvp.py
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_TMP_DIR = tempfile.mkdtemp(prefix="wenwen_test_")
os.environ["WENWEN_QUOTA_DB"] = str(Path(_TMP_DIR) / "quota_test.db")
os.environ["WENWEN_TZ"] = "Asia/Shanghai"

from starlette.datastructures import Headers  # noqa: E402

from src.verify_api import quota as q  # noqa: E402


def _insert_code(raw_code: str, owner: str = "tester", expires_at: str | None = None, active: int = 1) -> None:
    with q._conn() as conn:
        conn.execute(
            """
            INSERT INTO web_codes(code_hash, code_prefix, owner, expires_at, is_active, created_at)
            VALUES(?,?,?,?,?,?)
            """,
            (
                q.hash_api_key(raw_code),
                f"{raw_code[:14]}...",
                owner,
                expires_at,
                active,
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        conn.commit()


class WebCodeTests(unittest.TestCase):
    def setUp(self):
        q._init_db()
        with q._conn() as conn:
            conn.execute("DELETE FROM web_codes")
            conn.execute("DELETE FROM web_code_usage")
            conn.commit()

    def test_valid_code_and_usage(self):
        raw, _, _ = q.generate_web_code()
        _insert_code(raw, owner="buyer_a")
        first = q.validate_web_code(raw, record_usage=True)
        self.assertTrue(first["allowed"])
        self.assertEqual(first["owner"], "buyer_a")
        self.assertEqual(first["today_used"], 1)

        second = q.validate_web_code(raw, record_usage=True)
        self.assertTrue(second["allowed"])
        self.assertEqual(second["today_used"], 2)

    def test_unknown_code(self):
        result = q.validate_web_code("ww_web_DEADBEEF00000000")
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "not_found")

    def test_expired_code(self):
        raw, _, _ = q.generate_web_code()
        expired = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        _insert_code(raw, expires_at=expired)
        result = q.validate_web_code(raw)
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "expired")

    def test_revoked_code(self):
        raw, _, _ = q.generate_web_code()
        _insert_code(raw, active=0)
        result = q.validate_web_code(raw)
        self.assertFalse(result["allowed"])
        self.assertEqual(result["reason"], "revoked")

    def test_permanent_code(self):
        raw, _, _ = q.generate_web_code()
        _insert_code(raw, expires_at=None)
        self.assertTrue(q.validate_web_code(raw)["allowed"])

    def test_parse_expiry(self):
        parsed = q._parse_expiry("2026-01-01T00:00:00+00:00")
        self.assertIsNotNone(parsed)
        self.assertIsNone(q._parse_expiry("not-a-date"))
        self.assertIsNone(q._parse_expiry(None))


class ClientIpTests(unittest.TestCase):
    def _request(self, headers: dict, host: str = "10.0.0.1"):
        return SimpleNamespace(headers=Headers(headers), client=SimpleNamespace(host=host))

    def test_x_real_ip_wins(self):
        req = self._request({"x-real-ip": "1.2.3.4", "x-forwarded-for": "9.9.9.9, 5.6.7.8"})
        self.assertEqual(q.get_client_ip(req), "1.2.3.4")

    def test_xff_last_hop(self):
        req = self._request({"x-forwarded-for": "9.9.9.9, 5.6.7.8"})
        self.assertEqual(q.get_client_ip(req), "5.6.7.8")

    def test_fallback_client_host(self):
        req = self._request({}, host="10.1.2.3")
        self.assertEqual(q.get_client_ip(req), "10.1.2.3")


class TimezoneTests(unittest.TestCase):
    def test_today_uses_business_timezone(self):
        expected = datetime.now(q.WENWEN_TZ).date().isoformat()
        # 极小概率跨午夜时秒级不一致，测试会重取一次
        self.assertIn(q._today(), {expected, datetime.now(q.WENWEN_TZ).date().isoformat()})


if __name__ == "__main__":
    unittest.main(verbosity=2)
