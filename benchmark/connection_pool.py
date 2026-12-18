"""Connection pool for the workload engine.

Wraps psycopg with an OAuth token that is refreshed before expiry. Supports the
connection-churn scenario (persistent vs per-op connect) and pool sizing capped
by the detected quota. Tokens are never logged.
"""
from __future__ import annotations

import queue
import threading
import time

from stresslab.config import Config
from stresslab.db import get_conn_info, mint_token


def _safe_close(conn) -> None:
    try:
        conn.close()
    except Exception:
        pass


class LakebasePool:
    def __init__(self, cfg: Config, size: int, database: str | None = None) -> None:
        self.cfg = cfg
        self.size = size
        self.database = database or cfg.database
        self._ci = get_conn_info(cfg, database=self.database)
        self._pool: queue.Queue = queue.Queue(maxsize=size)
        self._lock = threading.Lock()
        self._opened = 0
        self._failed = 0
        self.statement_timeout_ms = int(cfg.lakebase.get("statement_timeout_ms", 30000))

    def _fresh_token(self) -> str:
        if self._ci.expired:
            with self._lock:
                if self._ci.expired:
                    self._ci.token = mint_token(self.cfg)
                    self._ci.token_minted_at = time.time()
        return self._ci.token

    def _new_conn(self):
        import psycopg
        conn = psycopg.connect(
            self._ci.dsn(), password=self._fresh_token(),
            connect_timeout=self.cfg.lakebase.get("connect_timeout_seconds", 15),
            autocommit=True,
        )
        with conn.cursor() as cur:
            cur.execute(f"SET statement_timeout = {self.statement_timeout_ms}")
        with self._lock:
            self._opened += 1
        return conn

    def warm(self, progress=None):
        """Open the pool's connections concurrently with a bounded wall-clock.

        Opening `size` connections one-by-one (size can be 100+) serially against
        a cold serverless endpoint could take minutes or wedge if a single
        connect hung, the worker then produced no samples and looked "stuck".
        We open them in parallel threads, tolerate individual failures, and cap
        the whole warm at a deadline so the run always proceeds with whatever
        connections came up. `progress(opened, target)` is called for feedback.
        """
        import threading
        target = self.size
        deadline = time.time() + max(30, self.cfg.lakebase.get("connect_timeout_seconds", 15) * 2)

        def _open_one():
            try:
                c = self._new_conn()
                self._pool.put_nowait(c)
            except Exception:
                with self._lock:
                    self._failed += 1

        threads = [threading.Thread(target=_open_one, daemon=True) for _ in range(target)]
        for t in threads:
            t.start()
        for t in threads:
            remaining = max(0.0, deadline - time.time())
            t.join(timeout=remaining)
        opened = self._pool.qsize()
        if progress:
            progress(opened, target)
        # Guarantee at least one usable connection so the scenario can run even
        # if warm-up mostly failed (acquire() will also lazily open more).
        if opened == 0:
            try:
                self._pool.put_nowait(self._new_conn())
            except Exception:
                with self._lock:
                    self._failed += 1

    def acquire(self, timeout: float = 10.0):
        try:
            return self._pool.get(timeout=timeout)
        except queue.Empty:
            return self._new_conn()

    def release(self, conn):
        try:
            if conn.closed:
                return
            self._pool.put_nowait(conn)
        except queue.Full:
            conn.close()

    def open_ephemeral(self):
        """For connection-churn: open a brand-new connection per op."""
        return self._new_conn()

    def close_all(self):
        # Close in parallel with a short bounded wait: a single connection whose
        # close() blocks (bad TCP state) must not wedge end-of-scenario cleanup
        # and leave the whole run stuck RUNNING. Leftover sockets are reclaimed
        # by the OS / server idle timeout anyway.
        import threading
        conns = []
        while not self._pool.empty():
            try:
                conns.append(self._pool.get_nowait())
            except Exception:
                break
        threads = [threading.Thread(target=lambda c=c: _safe_close(c), daemon=True) for c in conns]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=3)

    @property
    def stats(self) -> dict:
        return {"opened": self._opened, "failed": self._failed, "idle": self._pool.qsize()}
