"""Generate the versioned graph export contract from runtime models."""
import json
from pathlib import Path

from .export_api import ExportPayload, ExportRequest, ExportTicket


def main():
    output = Path(__file__).resolve().parents[1] / "contracts/export-v1.schema.json"
    catalog = {
        "contract_version": "graph-export-v1",
        "request": ExportRequest.model_json_schema(),
        "ticket": ExportTicket.model_json_schema(),
        "download_json": ExportPayload.model_json_schema(),
        "csv": {"encoding": "UTF-8-BOM", "columns": ["schema_version", "kind", "id", "from_id", "to_id",
                                                     "source_id", "field", "value", "revision_id"],
                "record_kinds": ["node", "node_source", "edge", "source"],
                "formula_escape": "prefix apostrophe when a cell begins, after whitespace, with = + - @",
                "line_ending": "CRLF"},
        "permissions": {"grant_default": "deny", "checks": ["root_category", "node",
                        "node_field", "edge", "edge_field", "source", "source_field"],
                        "recheck": ["generation", "download"],
                        "download_on_change": "404 RESOURCE_NOT_FOUND"},
        "limits": {"nodes": 100, "edges": 200, "sources": 200, "ticket_minutes": 10},
    }
    output.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n")
    print("WROTE export-v1.schema.json")


if __name__ == "__main__":
    main()
