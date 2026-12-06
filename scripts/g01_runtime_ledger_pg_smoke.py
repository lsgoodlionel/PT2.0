"""Disposable 001-016 runtime ledger fail-closed probe; restores its own mutations."""
import json
import os

import psycopg

from ptbe.db import Database


assert os.environ.get('PTBE_ROLE_TEST_DISPOSABLE') == '1'
owner_url = os.environ['PTBE_MIGRATOR_TEST_URL']
runtime_url = os.environ['PTBE_DATABASE_URL']
Database(runtime_url, mode='runtime')


def must_fail(label):
    try:
        Database(runtime_url, mode='runtime')
    except RuntimeError:
        return label
    raise AssertionError(label + ' unexpectedly started')


checks = []
with psycopg.connect(owner_url, autocommit=True) as owner:
    old = owner.execute("SELECT checksum,applied_at FROM schema_migrations "
                        "WHERE version='016_g01_review_audit'").fetchone()
    assert old and old[0] and old[1]
    try:
        owner.execute("DELETE FROM schema_migrations WHERE version='016_g01_review_audit'")
        checks.append(must_fail('missing_016'))
    finally:
        owner.execute("INSERT INTO schema_migrations(version,checksum,applied_at) VALUES (%s,%s,%s)",
                      ('016_g01_review_audit', old[0], old[1]))
    try:
        owner.execute("UPDATE schema_migrations SET checksum=%s WHERE version='016_g01_review_audit'",
                      ('0'*64,))
        checks.append(must_fail('changed_checksum'))
    finally:
        owner.execute("UPDATE schema_migrations SET checksum=%s WHERE version='016_g01_review_audit'",
                      (old[0],))
    try:
        owner.execute("INSERT INTO schema_migrations(version,checksum) VALUES ('999_unknown','x')")
        checks.append(must_fail('extra_version'))
    finally:
        owner.execute("DELETE FROM schema_migrations WHERE version='999_unknown'")
    try:
        owner.execute('ALTER TABLE kb_source_write_audit_events RENAME TO kb_source_write_audit_hidden')
        checks.append(must_fail('missing_required_table'))
    finally:
        owner.execute('ALTER TABLE kb_source_write_audit_hidden RENAME TO kb_source_write_audit_events')
Database(runtime_url, mode='runtime')
print(json.dumps({'status':'ok','checks':checks,'restored':True,'runtime_ddl':False},sort_keys=True))
