"""Static inventory for the synthetic G01 runtime role gate.

This is a scope map, not a GRANT generator: dynamic SQL and branch-specific
queries require route-level tests before a production privilege decision.
"""

import json
import re
from pathlib import Path


root = Path(__file__).resolve().parents[1]
postgres = root / "api/postgres"
sql = "\n".join(path.read_text() for path in sorted(postgres.glob("*.sql")))
tables = set(re.findall(r"CREATE TABLE(?: IF NOT EXISTS)?\s+([a-z_][a-z_0-9]*)", sql, re.I))
tables.add("schema_migrations")  # created in Database._initialize_postgres
modules = sorted((root / "api/ptbe").glob("*.py"))
ready = (root / "api/entrypoint.py").read_text()

items = []
for table in sorted(tables):
    reference_files = [path.name for path in modules if path.name != "db.py" and
                       re.search(r"\b" + re.escape(table) + r"\b", path.read_text())]
    items.append({"table": table, "runtime_module_references": reference_files,
                  "readiness_reference": bool(re.search(r"\b" + re.escape(table) + r"\b", ready)),
                  "requires_route_level_review": bool(reference_files)})

worker = (root / "api/worker.py").read_text()
assert "Database" not in worker and "PTBE_DATABASE_URL" not in worker
compose = (root / "compose.yaml").read_text()
assert "postgresql://pt2:${DB_PASSWORD}@db:5432/pt2" in compose
assert "python\", \"-m\", \"api.worker" in compose
result = {
    "baseline": "1c74b158234270f43241ea6a298be45f8b314f70",
    "table_count": len(items),
    "runtime_module_referenced_count": sum(bool(item["runtime_module_references"]) for item in items),
    "readiness_only_tables": [item["table"] for item in items
                              if item["readiness_reference"] and not item["runtime_module_references"]],
    "worker_database_connection": False,
    "compose_api_uses_owner": True,
    "production_grants_approved": False,
    "tables": items,
}
print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
