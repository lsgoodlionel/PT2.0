"""Real loopback Nginx -> Uvicorn -> non-owner PG synthetic smoke."""
import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen


BASE = 'http://127.0.0.1:8080'


def call(path, method='GET', body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    request = Request(BASE + path, data=data, method=method,
                      headers={'Content-Type': 'application/json', **(headers or {})})
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read()), dict(response.headers)
    except HTTPError as exc:
        return exc.code, json.loads(exc.read()), dict(exc.headers)


ready = call('/api/v1/readiness')
assert ready[0] == 200 and ready[1]['migration_state'] == '001-016_verified'
assert call('/api/v1/health')[0] == 200
read = call('/api/v1/ops/kb/packages/RUNTIME-A/sources/SYN-S1/uses/link/eligibility',
            headers={'Cookie': 'pt_session=reviewer-session'})
assert read[0] == 200 and read[1]['allowed'] and read[2].get('cache-control') == 'no-store'
path = '/api/v1/ops/kb/source-reviewer-grants'
body = {'target_actor_id': 'reviewer', 'domain_code': 'domain-a', 'action': 'grant',
        'authority_ref': 'synthetic-http', 'reason': 'synthetic runtime HTTP'}
headers = {'Cookie': 'pt_session=admin-session; pt_csrf=csrf',
           'X-CSRF-Token': 'csrf', 'Idempotency-Key': 'runtime-http-grant'}
cross = call(path, 'POST', body, {**headers, 'Origin': 'https://attacker.invalid'})
assert cross[0] == 403 and cross[1]['error']['code'] == 'CSRF_REQUIRED'
allowed = call(path, 'POST', body, {**headers, 'Origin': BASE})
assert allowed[0] == 200 and allowed[1]['publishable'] is False
print(json.dumps({'status':'ok','readiness':ready[0],'health':200,
                  'g01_read_allowed':True,'cross_origin':cross[0],
                  'same_origin_write':allowed[0],'cache_no_store':True},sort_keys=True))
