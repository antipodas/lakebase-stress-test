"""Lakebase (Postgres) connection helpers.

OAuth tokens are minted on demand via the Databricks CLI (never stored, never
logged). Host/user are resolved from the CLI. Nothing sensitive is printed.
"""
from __future__ import annotations

import json
import subprocess
import time
from dataclasses import dataclass
from functools import lru_cache

from .config import Config


class LakebaseAuthError(RuntimeError):
    pass


def _cli(args: list[str]) -> str:
    proc = subprocess.run(args, capture_output=True, text=True)
    if proc.returncode != 0:
        # Redact anything token-like from stderr before surfacing.
        err = proc.stderr.strip()
        raise LakebaseAuthError(f"CLI failed ({' '.join(args[:3])}...): {err[:400]}")
    return proc.stdout


@dataclass
class ConnInfo:
    host: str
    user: str
    database: str
    token: str
    token_minted_at: float
    sslmode: str = "require"
    port: int = 5432

    @property
    def expired(self) -> bool:
        # OAuth DB credentials last ~1h; refresh a bit early.
        return (time.time() - self.token_minted_at) > 3000

    def dsn(self, database: str | None = None) -> str:
        db = database or self.database
        return (f"host={self.host} port={self.port} dbname={db} "
                f"user={self.user} sslmode={self.sslmode}")


@lru_cache(maxsize=4)
def _host_for(cfg_key: str, branch_path: str, profile: str) -> str:
    out = _cli(["databricks", "postgres", "list-endpoints", branch_path,
                "--profile", profile, "--output", "json"])
    endpoints = json.loads(out)
    if not endpoints:
        raise LakebaseAuthError(f"No endpoints on {branch_path}")
    host = endpoints[0]["status"]["hosts"]["host"]
    return host


@lru_cache(maxsize=2)
def _user_for(profile: str) -> str:
    out = _cli(["databricks", "current-user", "me", "--profile", profile, "--output", "json"])
    return json.loads(out)["userName"]


def _endpoint_path(cfg: Config) -> str | None:
    """Autoscaling endpoint resource path for token minting, if configured."""
    lb = cfg.lakebase
    proj = lb.get("project_id"); branch = lb.get("branch_id")
    ep = lb.get("primary_endpoint_id", "primary")
    if lb.get("tier") == "autoscaling" and proj and branch:
        return f"projects/{proj}/branches/{branch}/endpoints/{ep}"
    return None


def _sdk_mint_token(cfg: Config) -> str | None:
    """Mint an OAuth database credential. Two tiers:

    * Autoscaling (``tier: autoscaling``): POST /api/2.0/postgres/credentials with
      the endpoint resource path. This is the tier whose CU scales with demand.
    * Provisioned (default): POST /api/2.0/database/credentials with instance_names.

    Uses whatever creds the environment provides, the App's SP env in an App,
    else the profile. Both paths support App service-principal federation once a
    matching Postgres role exists on the branch/instance.
    """
    global _LAST_MINT_ERROR
    import uuid
    w = _ws_client(cfg)
    ep_path = _endpoint_path(cfg)

    if ep_path:
        # ---- Autoscaling: postgres/credentials keyed by endpoint path ----
        try:
            pg = getattr(w, "postgres", None)
            if pg is not None and hasattr(pg, "generate_database_credential"):
                cred = pg.generate_database_credential(endpoint=ep_path)
                if getattr(cred, "token", None):
                    return cred.token
        except Exception as exc:  # noqa: BLE001
            _LAST_MINT_ERROR = f"pg-typed: {type(exc).__name__}: {str(exc)[:150]}"
        try:
            resp = w.api_client.do("POST", "/api/2.0/postgres/credentials",
                                   body={"endpoint": ep_path})
            tok = (resp or {}).get("token")
            if tok:
                return tok
            _LAST_MINT_ERROR = f"pg-rest: no token in response {str(resp)[:120]}"
        except Exception as exc:  # noqa: BLE001
            _LAST_MINT_ERROR = f"pg-rest: {type(exc).__name__}: {str(exc)[:150]}"
        return None

    # ---- Provisioned: database/credentials keyed by instance name ----
    # 1) typed SDK helper (newer SDKs)
    try:
        db = getattr(w, "database", None)
        if db is not None and hasattr(db, "generate_database_credential"):
            cred = db.generate_database_credential(
                request_id=str(uuid.uuid4()), instance_names=[cfg.instance_name])
            if getattr(cred, "token", None):
                return cred.token
    except Exception as exc:  # noqa: BLE001
        _LAST_MINT_ERROR = f"typed: {type(exc).__name__}: {str(exc)[:150]}"
    # 2) raw REST, version-independent (works on serverless' bundled SDK)
    try:
        resp = w.api_client.do(
            "POST", "/api/2.0/database/credentials",
            body={"request_id": str(uuid.uuid4()), "instance_names": [cfg.instance_name]})
        tok = (resp or {}).get("token")
        if tok:
            return tok
        _LAST_MINT_ERROR = f"rest: no token in response {str(resp)[:120]}"
    except Exception as exc:  # noqa: BLE001
        _LAST_MINT_ERROR = f"rest: {type(exc).__name__}: {str(exc)[:150]}"
    return None


_LAST_MINT_ERROR: str | None = None


def _ws_client(cfg: Config):
    """Construct a WorkspaceClient for the right auth context:
    - App: SP creds injected as env (DATABRICKS_CLIENT_ID) → no-arg client.
    - Job / Databricks Runtime (serverless): ambient notebook auth → no-arg client.
    - Local dev: the configured CLI profile.
    """
    import os
    from databricks.sdk import WorkspaceClient
    if (os.environ.get("DATABRICKS_CLIENT_ID")
            or os.environ.get("LAKEBASE_HOST")
            or os.environ.get("DATABRICKS_RUNTIME_VERSION")
            or os.environ.get("DB_IS_DRIVER")):
        return WorkspaceClient()
    return WorkspaceClient(profile=cfg.profile)


def mint_token(cfg: Config) -> str:
    """Mint an OAuth database credential for the instance (SDK-based)."""
    tok = _sdk_mint_token(cfg)
    if not tok:
        raise LakebaseAuthError(
            f"could not mint database credential for instance {cfg.instance_name}: "
            f"{_LAST_MINT_ERROR or 'unknown error'}")
    return tok


def _resolve_user(cfg: Config) -> str:
    """The role to connect as. The OAuth token maps to the caller's identity:
    inside an App the service principal's application id (DATABRICKS_CLIENT_ID, which
    is also the name of the federated Postgres role); on a Job/serverless the SDK
    resolves the running identity; else the CLI current-user (local dev)."""
    import os
    u = os.environ.get("LAKEBASE_USER") or os.environ.get("PGUSER")
    if u:
        return u
    if os.environ.get("DATABRICKS_CLIENT_ID"):
        return os.environ["DATABRICKS_CLIENT_ID"]
    # On a Job/serverless there is no CLI; use the SDK to resolve identity.
    if os.environ.get("DATABRICKS_RUNTIME_VERSION") or os.environ.get("DB_IS_DRIVER"):
        try:
            return _ws_client(cfg).current_user.me().user_name
        except Exception:
            pass
    return _user_for(cfg.profile)


_INSTANCE_DNS: dict[str, str] = {}


def _instance_dns(cfg: Config) -> str | None:
    """Read-write DNS of the database instance, from the workspace (raw REST, so it does
    not depend on the installed SDK version). Cached per instance name."""
    name = cfg.instance_name
    if name not in _INSTANCE_DNS:
        try:
            resp = _ws_client(cfg).api_client.do(
                "GET", f"/api/2.0/database/instances/{name}")
            dns = (resp or {}).get("read_write_dns")
        except Exception:  # noqa: BLE001
            dns = None
        if not dns:
            return None
        _INSTANCE_DNS[name] = dns
    return _INSTANCE_DNS[name]


def _resolve_host(cfg: Config) -> str:
    import os
    host = os.environ.get("LAKEBASE_HOST") or os.environ.get("PGHOST") or cfg.instance_dns
    if not host and cfg.lakebase.get("tier") != "autoscaling":
        host = _instance_dns(cfg)
    return host or ""


def get_conn_info(cfg: Config, database: str | None = None) -> ConnInfo:
    """Resolve host/user/token for the configured Lakebase instance.

    Works both locally (profile) and inside a Databricks App (SP env creds),
    because everything goes through the SDK + instance DNS.
    """
    host = _resolve_host(cfg)
    if not host:
        raise LakebaseAuthError(
            f"no Lakebase host: instance {cfg.instance_name} has no read_write_dns yet "
            "(is it AVAILABLE?), or set lakebase.instance_dns / LAKEBASE_HOST")
    user = _resolve_user(cfg)
    import os
    token = os.environ.get("PGPASSWORD") or mint_token(cfg)
    return ConnInfo(
        host=host, user=user, database=database or cfg.database,
        token=token, token_minted_at=time.time(),
        sslmode=cfg.lakebase.get("sslmode", "require"),
    )


def connect(cfg: Config, database: str | None = None):
    """Open a psycopg connection. Requires psycopg (v3)."""
    import psycopg
    ci = get_conn_info(cfg, database=database)
    return psycopg.connect(ci.dsn(), password=ci.token,
                           connect_timeout=cfg.lakebase.get("connect_timeout_seconds", 15))
