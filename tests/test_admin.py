#!/usr/bin/env python3
"""Offline tests for the founder dashboard: admin allowed, non-admin denied, signed-out denied, aggregates only."""
import datetime as dt, importlib.util, os, sys, tempfile, unittest

TMP = tempfile.mkdtemp(prefix="chronos-admin-")
os.environ.pop("DATABASE_URL", None)
os.environ["SQLITE_PATH"] = os.path.join(TMP, "test.db")
os.environ["SECRET_KEY"] = "test-secret-key-not-used-in-production"
os.environ.pop("REQUIRE_LOGIN", None)
ADMIN = "boss@example.test"          # test-only address; the real one lives in the ADMIN_EMAILS env var
os.environ["ADMIN_EMAILS"] = " " + ADMIN.upper() + " , other-admin@example.test"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("chronos_web_admin", os.path.join(ROOT, "web", "app.py"))
web = importlib.util.module_from_spec(spec)
sys.modules["chronos_web_admin"] = web
spec.loader.exec_module(web)
auth, admin = web.auth, web.admin
PW = "correct horse battery"
IP = {"REMOTE_ADDR": "203.0.113.77"}


class TestAdmin(unittest.TestCase):
    def setUp(self):
        auth.reset_engine()
        if os.path.exists(os.environ["SQLITE_PATH"]):
            os.remove(os.environ["SQLITE_PATH"])
        auth.reset_auth_limits(); web.reset_rate_limits(); admin.reset_seen()
        os.environ["ADMIN_EMAILS"] = " " + ADMIN.upper() + " , other-admin@example.test"
        web.app.config["TESTING"] = True

    def signed_in(self, email):
        auth.create_user(email, PW)
        c = web.app.test_client()
        tok = c.get("/api/auth/me", environ_base=IP).get_json()["csrf"]
        r = c.post("/api/auth/signin", json={"email": email, "password": PW}, headers={"X-CSRF-Token": tok}, environ_base=IP)
        self.assertEqual(r.status_code, 200)
        return c

    def test_signed_out_denied(self):
        c = web.app.test_client()
        self.assertEqual(c.get("/admin").status_code, 404)
        self.assertEqual(c.get("/api/admin/stats").status_code, 404)
        self.assertNotIn(b"Founder", c.get("/admin").data)

    def test_non_admin_denied(self):
        c = self.signed_in("someone@example.test")
        self.assertEqual(c.get("/admin").status_code, 404)
        r = c.get("/api/admin/stats")
        self.assertEqual(r.status_code, 404)
        self.assertNotIn("totals", r.get_json())

    def test_no_env_var_denies_everyone(self):
        c = self.signed_in(ADMIN)
        os.environ.pop("ADMIN_EMAILS")
        self.assertEqual(c.get("/admin").status_code, 404)
        self.assertEqual(c.get("/api/admin/stats").status_code, 404)

    def test_admin_allowed_and_aggregate_only(self):
        self.signed_in("a@example.test"); self.signed_in("b@example.test")
        c = self.signed_in(ADMIN)
        page = c.get("/admin")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Founder dashboard", page.data)
        self.assertIn(b"Copy trading", page.data)
        self.assertEqual(page.headers["Cache-Control"].split(",")[0], "no-cache")
        r = c.get("/api/admin/stats?days=14")
        self.assertEqual(r.status_code, 200)
        d = r.get_json()
        self.assertEqual(d["totals"]["users"], 3)
        self.assertEqual(len(d["signups"]["daily"]), 14)
        self.assertEqual(d["signups"]["windows"]["today"], 3)
        raw = r.get_data(as_text=True).lower()
        for needle in ("example.test", "password", "scrypt", "hash", "@"):
            self.assertNotIn(needle, raw)

    def test_active_and_features_from_events(self):
        c = self.signed_in(ADMIN)           # sign-in event
        c.get("/api/auth/me", environ_base=IP)   # 'seen'
        d = c.get("/api/admin/stats").get_json()
        self.assertEqual(d["active"]["dau_today"], 1)
        self.assertEqual(d["active"]["wau"], 1)
        self.assertEqual(d["features"]["backtests_tracked"]["total"], 0)
        admin.record_event(None, "backtest"); admin.record_event(1, "backtest")
        d = c.get("/api/admin/stats").get_json()
        self.assertEqual(d["features"]["backtests_tracked"]["total"], 2)
        self.assertEqual(d["features"]["backtests_tracked"]["signed_out"], 1)

    def test_retention_only_counts_elapsed_windows(self):
        u = auth.create_user("old@example.test", PW)
        new = auth.create_user("new@example.test", PW)
        from sqlalchemy import update
        old_day = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=20)
        with auth.engine().begin() as c:
            c.execute(update(auth.users).where(auth.users.c.id == u["id"]).values(created_at=old_day))
            c.execute(admin.activity_events.insert().values(user_id=u["id"], kind="seen", created_at=old_day + dt.timedelta(days=3)))
        d = admin.compute_stats(30)
        r = d["retention"]["day_1_to_7"]
        self.assertEqual(r["eligible_users"], 1)       # the brand-new user's window has not elapsed
        self.assertEqual(r["returned"], 1)
        self.assertEqual(d["retention"]["day_8_to_30"]["eligible_users"], 0)
        self.assertIsNone(d["retention"]["day_8_to_30"]["percent"])

    def test_tracking_failure_never_breaks_requests(self):
        auth.reset_engine()
        admin.record_event(999999, "seen")   # unknown user id (FK is not enforced by sqlite) must not raise


if __name__ == "__main__":
    unittest.main()
