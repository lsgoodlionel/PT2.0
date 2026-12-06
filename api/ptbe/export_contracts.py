import json
from pathlib import Path
from .app import create_app
from .contracts import Category, Concept, Manifest, Placement, Relation, Source, CONCEPT_TYPES, RELATION_TYPES


def main():
    root = Path(__file__).resolve().parents[1] / "contracts"
    root.mkdir(exist_ok=True)
    app = create_app(str(root / ".contract.sqlite3"))
    (root / "openapi-v1.json").write_text(json.dumps(app.openapi(), ensure_ascii=False, indent=2) + "\n")
    schemas = {"$schema": "https://json-schema.org/draft/2020-12/schema",
               "title": "PT2.0 KB package v1 schema catalog",
               "schema_version": 1, "relation_vocabulary_version": 1,
               "format": "JSON manifest + NDJSON record files",
               "manifest": Manifest.model_json_schema(),
               "records": {name: model.model_json_schema() for name, model in {
                   "categories": Category, "concepts": Concept, "placements": Placement,
                   "sources": Source, "relations": Relation}.items()}}
    (root / "kb-package-v1.schema.json").write_text(json.dumps(schemas, ensure_ascii=False, indent=2) + "\n")
    relation_types = {"version": 1, "status": "candidate_for_kb_review", "types": RELATION_TYPES}
    (root / "relation-types-v1.json").write_text(json.dumps(relation_types, ensure_ascii=False, indent=2) + "\n")
    concept_types = {"version": 1, "status": "candidate_for_kb_review", "types": [
        {"code": code, "label": label} for code, label in zip(CONCEPT_TYPES,
        ["通用", "对象", "材料", "工序", "设备", "岗位", "服务", "方法", "术语"])]}
    (root / "concept-types-v1.json").write_text(json.dumps(concept_types, ensure_ascii=False, indent=2) + "\n")
    (root / ".contract.sqlite3").unlink()


if __name__ == "__main__":
    main()
