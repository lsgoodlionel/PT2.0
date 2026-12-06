"""Runtime-only storage validation never installs a schema."""
from pathlib import Path
import hashlib
import tempfile
import unittest

from ptbe.db import Database


class RuntimeModeTest(unittest.TestCase):
    def test_sqlite_runtime_requires_existing_exact_016(self):
        with tempfile.TemporaryDirectory() as temp:
            path = str(Path(temp) / 'store.sqlite3')
            with self.assertRaises(RuntimeError):
                Database(path, mode='runtime')
            self.assertFalse(Path(path).exists())
            installed = Database(path, mode='migrate')
            Database(path, mode='runtime')
            with installed.transaction() as conn:
                conn.execute("UPDATE g01_sqlite_migrations SET checksum=? WHERE version='016_g01_review_audit'",
                             ('0'*64,))
            with self.assertRaisesRegex(RuntimeError, 'ledger mismatch'):
                Database(path, mode='runtime')
            with installed.transaction() as conn:
                checksum = hashlib.sha256((Path(__file__).parents[1] /
                    'sqlite/016_g01_review_audit.sql').read_bytes()).hexdigest()
                conn.execute("UPDATE g01_sqlite_migrations SET checksum=? WHERE version='016_g01_review_audit'",
                             (checksum,))
                conn.execute("INSERT INTO g01_sqlite_migrations VALUES (?,?,?)", ('999_unknown','x','now'))
            with self.assertRaisesRegex(RuntimeError, 'ledger mismatch'):
                Database(path, mode='runtime')


if __name__ == '__main__':
    unittest.main()
