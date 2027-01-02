"""Postgres persistence for the single-owner cloud deployment; SQLite stays local."""
from contextlib import contextmanager
from pathlib import Path
import json
import re
import hashlib
from uuid import UUID

LOCK_ID = 2146824041
MAX_ARTIFACT_BYTES = 100_000_000

def database_ready(url):
    """Check the application role's required privileges without reading user data."""
    import psycopg
    try:
        with psycopg.connect(url, connect_timeout=3, autocommit=True, prepare_threshold=None) as conn:
            conn.execute("SET statement_timeout = 3000")
            row = conn.execute("""SELECT
                has_schema_privilege(current_user, 'job_agent_private', 'USAGE') AND
                has_schema_privilege(current_user, 'job_agent_private', 'CREATE') AND
                has_function_privilege(current_user, 'job_agent_private.ensure_workspace(uuid)', 'EXECUTE') AND
                has_table_privilege(current_user, 'job_agent_private.auth_rate_limits', 'INSERT') AND
                has_table_privilege(current_user, 'job_agent_private.auth_rate_limits', 'UPDATE') AND
                has_table_privilege(current_user, 'job_agent_private.auth_rate_limits', 'SELECT')""").fetchone()
            return bool(row and row[0])
    except psycopg.Error:
        return False

class Busy(RuntimeError):
    pass

class Row(dict):
    def __getitem__(self, key):
        return list(self.values())[key] if isinstance(key,int) else super().__getitem__(key)

def row_factory(cursor):
    names = [col.name for col in cursor.description] if cursor.description else []
    return lambda values: Row(zip(names, values))

class Adapter:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, args=()):
        sql = sql.strip()
        if sql == "BEGIN IMMEDIATE":
            return self.conn.execute("SELECT 1")
        sql = sql.replace("INTEGER PRIMARY KEY AUTOINCREMENT","BIGSERIAL PRIMARY KEY")
        if sql.startswith("INSERT OR IGNORE INTO"):
            sql = sql.replace("INSERT OR IGNORE INTO","INSERT INTO",1) + " ON CONFLICT DO NOTHING"
        return self.conn.execute(sql.replace("?","%s"),args)

    def executescript(self, sql):
        for stmt in sql.split(";"):
            if stmt.strip():
                self.execute(stmt)

class CloudDB:
    def __init__(self, conn):
        self.conn = conn

    @classmethod
    @contextmanager
    def open(cls, url, tenant_id=None):
        import psycopg
        # A direct connection (not transaction-pooled) is required for a session lock.
        with psycopg.connect(url, autocommit=True, row_factory=row_factory, connect_timeout=10,
                             prepare_threshold=None) as conn:
            conn.execute("SET statement_timeout = 15000")
            lock_id=LOCK_ID
            if tenant_id is None:
                conn.execute("SET search_path TO job_agent_private, pg_catalog")
            else:
                from psycopg import sql
                tenant_id=str(UUID(str(tenant_id)))
                schema=conn.execute("SELECT job_agent_private.ensure_workspace(%s::uuid)",(tenant_id,)).fetchone()[0]
                if schema != "ja_u_"+tenant_id.replace("-",""):
                    raise ValueError("Invalid workspace schema")
                conn.execute(sql.SQL("SET search_path TO {}, pg_catalog").format(sql.Identifier(schema)))
                lock_id=int.from_bytes(hashlib.sha256(tenant_id.encode()).digest()[:8],"big",signed=True)
            if not conn.execute("SELECT pg_try_advisory_lock(%s)",(lock_id,)).fetchone()[0]:
                raise Busy("Another cloud operation is active. Retry later.")
            try:
                conn.execute("""CREATE TABLE IF NOT EXISTS cloud_state (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL)""")
                conn.execute("""CREATE TABLE IF NOT EXISTS cloud_artifacts (
                    key TEXT PRIMARY KEY, payload BYTEA NOT NULL)""")
                yield cls(conn)
            finally:
                conn.execute("SELECT pg_advisory_unlock(%s)",(lock_id,))

    @contextmanager
    def connection(self):
        with self.conn.transaction():
            yield Adapter(self.conn)

    def get(self,key,default=None):
        row=self.conn.execute("SELECT value FROM cloud_state WHERE key=%s",(key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self,key,value):
        self.conn.execute("""INSERT INTO cloud_state(key,value) VALUES(%s,%s)
            ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value""",(key,json.dumps(value,ensure_ascii=False)))

    def store_artifacts(self,conn,application_id,paths):
        total = conn.execute("SELECT COALESCE(sum(octet_length(payload)),0) FROM cloud_artifacts").fetchone()[0]
        records={k:Path(p).read_bytes() for k,p in paths.items()}
        if total + sum(map(len,records.values())) > MAX_ARTIFACT_BYTES:
            raise ValueError("Cloud artifact storage safety cap reached")
        result={}
        for k,payload in records.items():
            key=f"{application_id}/{Path(paths[k]).name}"
            conn.execute("INSERT INTO cloud_artifacts(key,payload) VALUES(?,?)",(key,payload))
            result[k]=key
        return result

    def artifact(self,key):
        if not isinstance(key,str) or not re.fullmatch(r"[0-9a-f]{32}/[A-Za-z0-9_.-]+",key):
            raise ValueError("Invalid artifact key")
        row=self.conn.execute("SELECT payload FROM cloud_artifacts WHERE key=%s",(key,)).fetchone()
        if not row:
            raise FileNotFoundError("Missing cloud artifact")
        return bytes(row[0])

    def hydrate(self,key,root):
        data=self.artifact(key)
        dest=Path(root)/key
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(data)
        return dest
