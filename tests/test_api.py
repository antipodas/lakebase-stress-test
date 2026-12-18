"""API: dry-run plan, full-test confirmation guard, SQL-explorer destructive guard.

Uses FastAPI TestClient. Endpoints needing a DB are patched to avoid a live
connection so these run offline.
"""
import pytest
from fastapi.testclient import TestClient

from app.backend import main


@pytest.fixture
def client():
    return TestClient(main.app)


def test_dry_run_returns_plan(client):
    r = client.post("/api/runs/dry_run", json={"mode": "smoke_test", "profile_id": "baseline"})
    assert r.status_code == 200
    plan = r.json()["plan"]
    assert plan["measurement_source"] == "configured"
    assert "estimated_ops" in plan


def test_dry_run_full_warns(client):
    r = client.post("/api/runs/dry_run", json={"mode": "full_test", "profile_id": "mixed_70_20_10"})
    plan = r.json()["plan"]
    assert any("500" in w for w in plan["warnings"])


def test_full_test_requires_confirmation(client, monkeypatch):
    # even before reaching DB, wrong phrase must 400
    r = client.post("/api/runs", json={"mode": "full_test", "profile_id": "baseline",
                                       "confirmation_phrase": "wrong"})
    assert r.status_code == 400
    assert "confirmation_phrase" in r.text


def test_profiles_endpoint(client):
    r = client.get("/api/profiles")
    assert r.status_code == 200
    ids = [p["profile_id"] for p in r.json()]
    assert "baseline" in ids and "hot_keys" in ids


class _FakeConn:
    closed = False
    def cursor(self): raise AssertionError("store is faked; cursor should not be used")
    def close(self): self.closed = True


def _patch_store(monkeypatch, store):
    monkeypatch.setattr(main, "connect", lambda *a, **k: _FakeConn())
    monkeypatch.setattr(main, "ResultsStore", lambda conn: store)


def test_delete_run_ok(client, monkeypatch):
    class Store:
        def delete_run(self, run_id):
            assert run_id == "run-abc"
            return True
    _patch_store(monkeypatch, Store())
    r = client.delete("/api/runs/run-abc")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "deleted" and body["run_id"] == "run-abc"


def test_delete_run_not_found(client, monkeypatch):
    class Store:
        def delete_run(self, run_id): return False
    _patch_store(monkeypatch, Store())
    r = client.delete("/api/runs/does-not-exist")
    assert r.status_code == 404


def test_delete_run_active_conflicts(client, monkeypatch):
    class Store:
        def delete_run(self, run_id):
            raise RuntimeError("run is still active (holds the benchmark lock)")
    _patch_store(monkeypatch, Store())
    r = client.delete("/api/runs/run-live")
    assert r.status_code == 409
    assert "active" in r.text.lower()


def test_delete_all_runs(client, monkeypatch):
    class Store:
        called_with = "unset"
        def delete_all_runs(self, older_than_days=None):
            self.called_with = older_than_days
            return 7
    store = Store()
    _patch_store(monkeypatch, store)
    r = client.request("DELETE", "/api/runs")
    assert r.status_code == 200
    body = r.json()
    assert body["deleted"] == 7 and body["scope"] == "all"
    assert store.called_with is None


def test_delete_all_runs_retention_purge(client, monkeypatch):
    class Store:
        def delete_all_runs(self, older_than_days=None):
            assert older_than_days == 90
            return 3
    _patch_store(monkeypatch, Store())
    r = client.request("DELETE", "/api/runs?older_than_days=90")
    assert r.status_code == 200
    body = r.json()
    assert body["deleted"] == 3 and body["scope"] == "older_than_90d"


def test_spa_fallback_serves_index(client):
    # A deep client-side route must return the SPA index.html, not a 404,
    # so a hard refresh on /results does not crash with {"detail":"Not Found"}.
    from pathlib import Path
    build = Path(__file__).resolve().parent.parent / "app" / "frontend" / "build" / "index.html"
    if not build.exists():
        import pytest
        pytest.skip("frontend not built: run `cd app/frontend && npm install && npm run build`")
    r = client.get("/results")
    assert r.status_code == 200
    assert "text/html" in r.headers.get("content-type", "")


def test_spa_fallback_does_not_mask_api(client):
    # Unknown /api routes must still 404 as JSON (never index.html).
    r = client.get("/api/does-not-exist")
    assert r.status_code == 404


def test_clear_lock_ok(client, monkeypatch):
    class Store:
        released = []
        def current_lock(self, name): return {"run_id": "run-old"}
        def release_lock(self, name): self.released.append(name)
    store = Store()
    _patch_store(monkeypatch, store)
    r = client.post("/api/locks/benchmark/clear")
    assert r.status_code == 200
    assert r.json()["was_held_by"] == "run-old"
    assert store.released == ["benchmark"]


def test_clear_lock_rejects_unknown_name(client):
    r = client.post("/api/locks/bogus/clear")
    assert r.status_code == 400


def test_query_explorer_blocks_destructive(client, monkeypatch):
    # Patch connect to a fake conn returning a destructive SQL for a key.
    class FakeCur:
        description = None
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, *a, **k): self._sql = a
        def fetchone(self): return ("DELETE FROM retail_ops.orders WHERE order_id=$1", True)
        def fetchmany(self, n): return []
    class FakeConn:
        def cursor(self): return FakeCur()
        def close(self): pass
    monkeypatch.setattr(main, "connect", lambda *a, **k: FakeConn())
    r = client.post("/api/queries/insert_order/run", json={"params": []})
    assert r.status_code == 403
    assert "blocked" in r.text.lower() or "not runnable" in r.text.lower()
