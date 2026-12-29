"""Generate a private reviewer report from a preflight-verified candidate package."""
import argparse
from collections import defaultdict
from html import escape
from pathlib import Path

from .kb_staging import preflight


def inventory(rows):
    categories = {r["code"]: r for r in rows["categories"]}
    locations = defaultdict(list)
    for row in rows["placements"]:
        if row["op"] == "archive":
            continue
        code = row["category_code"]
        trail = []
        while code:
            category = categories[code]
            if category["op"] == "archive":
                break
            trail.append(category["title"])
            code = category["parent_code"]
        else:
            locations[row["concept_code"]].append(" › ".join(reversed(trail)))
    return [(r["code"], r["title"], sorted(locations[r["code"]]))
            for r in sorted(rows["concepts"], key=lambda r: r["code"])
            if r["op"] != "archive"]


def render(package_dir):
    manifest, rows = preflight(package_dir)
    concepts = inventory(rows)
    items = []
    missing = multiple = 0
    for code, title, paths in concepts:
        kind = "missing" if not paths else "multiple" if len(paths) > 1 else "single"
        missing += kind == "missing"
        multiple += kind == "multiple"
        label = f"{len(paths)} 个目录" if paths else "待安放"
        lines = "".join(f"<li>{escape(p)}</li>" for p in paths)
        body = f"<ul>{lines}</ul>" if paths else "<p>此概念已登记，候选包中尚无有效目录安放。</p>"
        items.append(f'<details data-kind="{kind}"><summary><strong>{escape(title)}</strong> '
                     f'<code>{escape(code)}</code><span>{label}</span></summary>{body}</details>')
    template = Path(__file__).with_name("kb_placement_coverage.html").read_text(encoding="utf-8")
    return (template.replace("{{version}}", escape(manifest.package_version))
            .replace("{{digest}}", escape(manifest.digest_sha256))
            .replace("{{total}}", str(len(concepts))).replace("{{placed}}", str(len(concepts)-missing))
            .replace("{{missing}}", str(missing)).replace("{{multiple}}", str(multiple))
            .replace("{{items}}", "\n".join(items)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(render(args.package), encoding="utf-8")
