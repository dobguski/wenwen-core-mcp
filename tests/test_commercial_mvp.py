"""最小商业闭环的离线单测：Web 口令生命周期、时区、XFF。

运行：
    python tests/test_commercial_mvp.py
"""
import importlib.util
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

_MWC_SPEC = importlib.util.spec_from_file_location(
    "manage_web_codes", ROOT / "scripts" / "manage_web_codes.py"
)
_mwc = importlib.util.module_from_spec(_MWC_SPEC)
_MWC_SPEC.loader.exec_module(_mwc)


def _insert_code(
    raw_code: str,
    owner: str = "tester",
    expires_at: str | None = None,
    active: int = 1,
    duration_days: int = 0,
    first_used_at: str | None = None,
    daily_limit: int = 50,
) -> None:
    with q._conn() as conn:
        conn.execute(
            """
            INSERT INTO web_codes(
                code_hash, code_prefix, owner, expires_at, duration_days,
                first_used_at, daily_limit, is_active, created_at
            )
            VALUES(?,?,?,?,?,?,?,?,?)
            """,
            (
                q.hash_api_key(raw_code),
                f"{raw_code[:14]}...",
                owner,
                expires_at,
                duration_days,
                first_used_at,
                daily_limit,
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
        result = q.validate_web_code("ww_web_TEST_NOT_A_REAL_CODE")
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

    def test_prepaid_card_activates_on_first_use(self):
        raw, _, _ = q.generate_web_code()
        _insert_code(raw, duration_days=30)
        result = q.validate_web_code(raw, record_usage=True)
        self.assertTrue(result["allowed"])
        with q._conn() as conn:
            row = conn.execute(
                "SELECT first_used_at, expires_at FROM web_codes WHERE code_hash = ?",
                (q.hash_api_key(raw),),
            ).fetchone()
        self.assertIsNotNone(row["first_used_at"])
        self.assertIsNotNone(row["expires_at"])
        first = row["first_used_at"]
        first_dt = datetime.fromisoformat(first)
        exp_dt = datetime.fromisoformat(row["expires_at"])
        self.assertAlmostEqual((exp_dt - first_dt).total_seconds(), 30 * 86400, delta=5)

        q.validate_web_code(raw, record_usage=True)
        with q._conn() as conn:
            again = conn.execute(
                "SELECT first_used_at FROM web_codes WHERE code_hash = ?",
                (q.hash_api_key(raw),),
            ).fetchone()
        self.assertEqual(again["first_used_at"], first)

    def test_read_only_validation_does_not_activate(self):
        raw, _, _ = q.generate_web_code()
        _insert_code(raw, duration_days=30)
        self.assertTrue(q.validate_web_code(raw, record_usage=False)["allowed"])
        with q._conn() as conn:
            row = conn.execute(
                "SELECT first_used_at, expires_at FROM web_codes WHERE code_hash = ?",
                (q.hash_api_key(raw),),
            ).fetchone()
        self.assertIsNone(row["first_used_at"])
        self.assertIsNone(row["expires_at"])

    def test_daily_limit(self):
        raw, _, _ = q.generate_web_code()
        _insert_code(raw, daily_limit=1)
        self.assertTrue(q.validate_web_code(raw, record_usage=True)["allowed"])
        second = q.validate_web_code(raw, record_usage=True)
        self.assertFalse(second["allowed"])
        self.assertEqual(second["reason"], "daily_limit")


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

    def test_xff_empty_tail_falls_back(self):
        req = self._request({"x-forwarded-for": "1.2.3.4, "}, host="10.1.2.3")
        self.assertEqual(q.get_client_ip(req), "10.1.2.3")

    def test_trust_proxy_off_uses_client_host(self):
        from unittest import mock
        req = self._request({"x-real-ip": "1.2.3.4"}, host="10.0.0.5")
        with mock.patch.object(q, "TRUST_PROXY", False):
            self.assertEqual(q.get_client_ip(req), "10.0.0.5")

    def test_invalid_forwarded_ip_falls_back(self):
        req = self._request(
            {"x-real-ip": "not-an-ip", "x-forwarded-for": "also-not-ip"},
            host="10.0.0.6",
        )
        self.assertEqual(q.get_client_ip(req), "10.0.0.6")


class ApiKeyQuotaTests(unittest.TestCase):
    def setUp(self):
        q._init_db()
        with q._conn() as conn:
            conn.execute("DELETE FROM api_keys")
            conn.execute("DELETE FROM api_key_daily_usage")
            conn.commit()

    def test_preview_respects_total_quota(self):
        raw, code_hash, prefix = q.generate_api_key()
        with q._conn() as conn:
            conn.execute(
                """
                INSERT INTO api_keys(
                    key_hash, key_prefix, owner, daily_limit, total_quota,
                    total_used, is_active, created_at
                ) VALUES(?,?,?,?,?,0,1,?)
                """,
                (code_hash, prefix, "tester", 100, 1, datetime.now(timezone.utc).isoformat()),
            )
            conn.commit()
        self.assertTrue(q.check_api_key_quota(raw, 1)["allowed"])
        self.assertFalse(q.check_api_key_quota(raw, 2)["allowed"])

    def test_preview_daily_and_revoked(self):
        raw, code_hash, prefix = q.generate_api_key()
        with q._conn() as conn:
            conn.execute(
                """
                INSERT INTO api_keys(
                    key_hash, key_prefix, owner, daily_limit, total_quota,
                    total_used, is_active, created_at
                ) VALUES(?,?,?,?,?,0,1,?)
                """,
                (code_hash, prefix, "tester", 1, -1, datetime.now(timezone.utc).isoformat()),
            )
            conn.commit()
        self.assertTrue(q.check_api_key_quota(raw, 1)["allowed"])
        self.assertFalse(q.check_api_key_quota(raw, 2)["allowed"])

        with q._conn() as conn:
            conn.execute("UPDATE api_keys SET is_active=0 WHERE key_hash=?", (code_hash,))
            conn.commit()
        revoked = q.check_api_key_quota(raw, 1)
        self.assertFalse(revoked["allowed"])
        self.assertEqual(revoked["code"], 403)


class ExtendActionTests(unittest.TestCase):
    def _row(self, expires_at=None, duration_days=0, first_used_at=None):
        return {
            "expires_at": expires_at,
            "duration_days": duration_days,
            "first_used_at": first_used_at,
        }

    def test_legacy_fixed_expiry_extends_from_now(self):
        now = datetime.now(timezone.utc)
        old = (now - timedelta(days=10)).isoformat()
        kind, value = _mwc._extend_action(self._row(expires_at=old), 30, now)
        self.assertEqual(kind, "expires")
        self.assertGreater(datetime.fromisoformat(value), now)

    def test_unactivated_duration_adds_days(self):
        kind, value = _mwc._extend_action(self._row(duration_days=30), 30, datetime.now(timezone.utc))
        self.assertEqual((kind, value), ("duration", 60))

    def test_permanent_cards_noop(self):
        now = datetime.now(timezone.utc)
        for row in (self._row(), self._row(first_used_at=now.isoformat())):
            kind, value = _mwc._extend_action(row, 30, now)
            self.assertEqual((kind, value), ("noop", None))


class TimezoneTests(unittest.TestCase):
    def test_today_uses_business_timezone(self):
        expected = datetime.now(q.WENWEN_TZ).date().isoformat()
        # 极小概率跨午夜时秒级不一致，测试会重取一次
        self.assertIn(q._today(), {expected, datetime.now(q.WENWEN_TZ).date().isoformat()})


if __name__ == "__main__":
    unittest.main(verbosity=2)
