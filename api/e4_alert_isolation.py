"""Accept only E4 alert task projects allocated to engineering or independent review."""
import re


PROJECT = re.compile(r"pt2_r29_i1_alert(?:eng|qa|ux)_[0-9a-f]{10}\Z")


def isolated_alert_project(environment, project):
    return environment == "test" and bool(PROJECT.fullmatch(project))
