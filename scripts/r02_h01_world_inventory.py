"""Freeze the 44 uncovered routes with source locations; no database writes."""
import json
from pathlib import Path

from api.entrypoint import app
from api.r02_readiness import COVERED_SLICE, registered_product_routes

routes = registered_product_routes(app)
uncovered = routes - COVERED_SLICE
assert len(uncovered) == 44, len(uncovered)
by_path = {}
for route in app.routes:
    if route.path.startswith('/api/v1/'):
        by_path[route.path] = route
rows = []
for method, path in sorted(uncovered):
    endpoint = by_path[path].endpoint
    source = Path(endpoint.__code__.co_filename).name
    family = ('h01_activation' if path in ('/api/v1/auth/activate', '/api/v1/auth/resend-activation')
              else 'world_read' if source == 'read_api.py'
              else 'other_unverified')
    rows.append({'method': method, 'path': path, 'source': source, 'family': family,
                 'selected_for_probe': family in ('h01_activation', 'world_read')})
assert sum(row['family'] == 'h01_activation' for row in rows) == 2
assert sum(row['family'] == 'world_read' for row in rows) == 8
print(json.dumps({'base': 'cf17522a4748b5ca5e0b1866c77388debedfabf3',
                  'uncovered_total': len(rows), 'h01': 2, 'world_read': 8,
                  'remaining_after_selected_routes': 34, 'full_app_ready': False,
                  'routes': rows}, ensure_ascii=False, sort_keys=True))
