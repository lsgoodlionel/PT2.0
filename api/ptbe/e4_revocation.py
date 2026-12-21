"""Backup-external session authority for an explicitly gated E4 restore."""

import os
import sqlite3
from pathlib import Path


class RevocationUnavailable(RuntimeError):
    pass


class RevocationLedger:
    def __init__(self, path, realm, minimum_revision):
        if not path or not realm or minimum_revision < 0:
            raise RevocationUnavailable("revocation authority configuration missing")
        self.path, self.realm, self.minimum_revision = Path(path), realm, minimum_revision
        self._read(lambda conn: None)

    @classmethod
    def initialize(cls, path, realm):
        """One-time source-side provisioning; never invoked by API startup or restore."""
        path = Path(path)
        if path.exists():
            raise RevocationUnavailable("revocation authority already exists")
        path.parent.mkdir(parents=True, exist_ok=True)
        old_umask = os.umask(0o077)
        try:
            conn = sqlite3.connect(path)
        finally:
            os.umask(old_umask)
        try:
            conn.execute("CREATE TABLE meta(realm TEXT PRIMARY KEY, revision INTEGER NOT NULL)")
            conn.execute("CREATE TABLE sessions(session_hash TEXT PRIMARY KEY, actor_id TEXT NOT NULL, revoked INTEGER NOT NULL CHECK(revoked IN (0,1)))")
            conn.execute("INSERT INTO meta VALUES (?,0)", (realm,))
            conn.commit()
        finally:
            conn.close()
        os.chmod(path, 0o600)
        return cls(path, realm, 0)

    def _read(self, operation, write=False):
        try:
            if not self.path.is_file() or self.path.stat().st_mode & 0o077:
                raise RevocationUnavailable("revocation authority missing or unsafe")
            conn = sqlite3.connect(self.path, timeout=5)
            try:
                conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                row = conn.execute("SELECT revision FROM meta WHERE realm=?", (self.realm,)).fetchone()
                if not row or row[0] < self.minimum_revision or conn.execute("SELECT count(*) FROM meta").fetchone()[0] != 1:
                    raise RevocationUnavailable("revocation authority stale or mismatched")
                result = operation(conn)
                conn.commit()
                return result
            except BaseException:
                conn.rollback()
                raise
            finally:
                conn.close()
        except (sqlite3.Error, OSError) as exc:
            raise RevocationUnavailable("revocation authority unavailable") from exc

    def revision(self):
        return self._read(lambda conn: conn.execute("SELECT revision FROM meta WHERE realm=?", (self.realm,)).fetchone()[0])

    def allows(self, session_hash, actor_id):
        def query(conn):
            row = conn.execute("SELECT actor_id,revoked FROM sessions WHERE session_hash=?", (session_hash,)).fetchone()
            return bool(row and row[0] == actor_id and not row[1])
        return self._read(query)

    def register(self, session_hash, actor_id):
        def write(conn):
            existing = conn.execute("SELECT actor_id,revoked FROM sessions WHERE session_hash=?", (session_hash,)).fetchone()
            if existing:
                if existing != (actor_id, 0):
                    raise RevocationUnavailable("session identity conflict")
                return
            conn.execute("INSERT INTO sessions VALUES (?,?,0)", (session_hash, actor_id))
            conn.execute("UPDATE meta SET revision=revision+1 WHERE realm=?", (self.realm,))
        self._read(write, True)

    def revoke(self, session_hash):
        def write(conn):
            changed = conn.execute("UPDATE sessions SET revoked=1 WHERE session_hash=? AND revoked=0", (session_hash,))
            if changed.rowcount:
                conn.execute("UPDATE meta SET revision=revision+1 WHERE realm=?", (self.realm,))
        self._read(write, True)

    def revoke_actor(self, actor_id):
        def write(conn):
            changed = conn.execute("UPDATE sessions SET revoked=1 WHERE actor_id=? AND revoked=0", (actor_id,))
            if changed.rowcount:
                conn.execute("UPDATE meta SET revision=revision+1 WHERE realm=?", (self.realm,))
        self._read(write, True)
