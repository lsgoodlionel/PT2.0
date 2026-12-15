"""Identify disposable CI projects without accepting arbitrary I1-like names."""

import re


def is_i1_ci_project(config):
    project = config["name"]
    if not re.fullmatch(r"pt2_r29_i1_h4(?:[a-z0-9]*)_[0-9a-f]{10}", project):
        return False
    for kind in ("networks", "volumes"):
        resources = config.get(kind, {})
        if not resources or any(
            item.get("external") or not item.get("name", "").startswith(project + "_")
            for item in resources.values()
        ):
            return False
    return all(
        port.get("host_ip") == "127.0.0.1"
        for service in config["services"].values()
        for port in service.get("ports", [])
    )


def is_ci_project(config):
    return config["name"].startswith("pt2_ci_") or is_i1_ci_project(config)
