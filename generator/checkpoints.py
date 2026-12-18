"""Checkpointing for resumable data generation.

Progress is written to ``retail_bench.benchmark_checkpoints`` after every N
batches. On restart the generator reads the last committed batch per table and
resumes, so a 500 GiB load survives a worker crash.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class TableProgress:
    load_id: str
    table_name: str
    last_batch: int
    rows_written: int
    bytes_estimated: int
    last_pk: int | None


class CheckpointStore:
    def __init__(self, conn) -> None:
        self.conn = conn

    def start_load(self, load_id: str, mode: str, target_bytes: int,
                   launched_by: str, seed: int) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """INSERT INTO retail_admin.load_registry
                     (load_id, mode, target_bytes, launched_by, seed, status)
                   VALUES (%s,%s,%s,%s,%s,'running')
                   ON CONFLICT (load_id) DO UPDATE SET status='running'""",
                (load_id, mode, target_bytes, launched_by, seed),
            )
        self.conn.commit()

    def record_batch(self, load_id: str, table: str, batch_index: int,
                     rows: int, bytes_est: int, last_pk: int | None,
                     status: str = "done") -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """INSERT INTO retail_bench.benchmark_checkpoints
                     (load_id, table_name, batch_index, rows_written,
                      bytes_estimated, last_pk, status)
                   VALUES (%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (load_id, table_name, batch_index)
                   DO UPDATE SET rows_written=EXCLUDED.rows_written,
                                 bytes_estimated=EXCLUDED.bytes_estimated,
                                 last_pk=EXCLUDED.last_pk,
                                 status=EXCLUDED.status,
                                 updated_at=now()""",
                (load_id, table, batch_index, rows, bytes_est, last_pk, status),
            )
        self.conn.commit()

    def progress(self, load_id: str, table: str) -> TableProgress:
        with self.conn.cursor() as cur:
            cur.execute(
                """SELECT COALESCE(MAX(batch_index),-1),
                          COALESCE(SUM(rows_written),0),
                          COALESCE(SUM(bytes_estimated),0),
                          MAX(last_pk)
                     FROM retail_bench.benchmark_checkpoints
                    WHERE load_id=%s AND table_name=%s AND status='done'""",
                (load_id, table),
            )
            row = cur.fetchone()
        # Postgres SUM()/MAX() come back as Decimal; coerce to int for arithmetic.
        return TableProgress(
            load_id, table,
            int(row[0]), int(row[1]), int(row[2]),
            int(row[3]) if row[3] is not None else None,
        )

    def finish_load(self, load_id: str, status: str, bytes_observed: int,
                    notes: str = "") -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """UPDATE retail_admin.load_registry
                      SET status=%s, finished_at=now(),
                          bytes_observed=%s, notes=%s
                    WHERE load_id=%s""",
                (status, bytes_observed, notes, load_id),
            )
        self.conn.commit()
