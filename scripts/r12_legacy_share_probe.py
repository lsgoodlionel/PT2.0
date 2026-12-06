"""Leave and verify an active pre-R12 share in this isolated synthetic PG."""
import secrets
import sys
from fastapi.testclient import TestClient
from api.entrypoint import app

mode = sys.argv[1]
assert mode in {'seed', 'verify'}
db = app.state.database
assert db.postgres
with db.connection() as conn:
    if mode == 'seed':
        row = conn.execute('SELECT * FROM personal_tree_shares ORDER BY created_at LIMIT 1').fetchone()
        assert row is not None
        tree = conn.execute('SELECT * FROM personal_trees WHERE id=?', (row['tree_id'],)).fetchone()
        assert tree is not None
    else:
        row = conn.execute('SELECT * FROM personal_tree_shares WHERE revoked_at IS NULL ORDER BY created_at DESC LIMIT 1').fetchone()
        assert row is not None

def session(actor_id):
    token, csrf = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    db.add_session(actor_id, token, csrf, '2099-01-01T00:00:00Z')
    return token, csrf

with TestClient(app) as client:
    if mode == 'seed':
        token, csrf = session(row['owner_id'])
        client.cookies.set('pt_session', token)
        client.cookies.set('pt_csrf', csrf)
        response = client.post('/api/v1/personal-trees/' + row['tree_id'] + '/shares',
            json={'expected_version': tree['current_version'], 'branch_root_id': row['branch_root_id'],
                  'recipient_account_id': row['recipient_id'], 'allow_copy': False, 'allow_export': False},
            headers={'X-CSRF-Token': csrf, 'Idempotency-Key': secrets.token_hex(12)})
        assert response.status_code == 201, response.status_code
        share_id = response.json()['share_id']
    else:
        share_id = row['id']
    token, csrf = session(row['recipient_id'])
    client.cookies.set('pt_session', token)
    client.cookies.set('pt_csrf', csrf)
    response = client.get('/api/v1/personal-tree-shares/' + share_id)
    assert response.status_code == 200, response.status_code
    assert response.json()['share_id'] == share_id
print('active legacy share authorization passed:', mode)
