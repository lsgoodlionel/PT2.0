"""An owner's library includes prior trees and never another owner's private trees."""
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from ptbe.app import create_app
from ptbe.db import Database


class PersonalTreeListingTest(unittest.TestCase):
    def test_scoped_summaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "library.db")
            db = Database(path)
            for actor in ("alice", "bob", "empty"):
                db.add_actor(actor, actor)
            with db.transaction() as conn:
                for tree, owner, title, rev in (
                    ("tree-a", "alice", "旧树", 3), ("tree-b", "bob", "另一棵树", 2)
                ):
                    conn.execute("INSERT INTO personal_trees VALUES (?,?,?,?,?,?,?)",
                                 (tree, owner, title, "root", rev, "2020-01-01", "2020-01-02"))
            with TestClient(create_app(path, allow_synthetic_auth=True)) as client:
                route = "/api/v1/personal-trees"
                self.assertEqual(client.get(route).status_code, 401)
                for actor, expected in (
                    ("alice", [{"tree_id": "tree-a", "title": "旧树", "revision": 3}]),
                    ("bob", [{"tree_id": "tree-b", "title": "另一棵树", "revision": 2}]),
                    ("empty", []),
                ):
                    response = client.get(route, headers={"Authorization": "Bearer " + actor})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                    self.assertEqual(response.json(), expected)
