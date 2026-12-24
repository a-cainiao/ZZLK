"""Canvas snapshots and the Studio file inspector must agree on the original bytes."""
import io
import json
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from test_canvas import CanvasCase, PNG, card


class CanvasBundleTests(CanvasCase):
    def versions(self, revision=0):
        return dict(revision=revision, canvas_revision=self.rev["revision"], layout_revision=self.rev["layout_revision"])

    def bundle(self, params, expected=200):
        response = self.client.get(self.base + "/bundle", params=params)
        self.assertEqual(response.status_code, expected, response.text if response.status_code != 200 else "")
        return response.content

    def metadata(self, params):
        with ZipFile(io.BytesIO(self.bundle(params))) as package:
            return json.loads(package.read("studio.json"))

    def check(self, revision=0):
        response = self.client.post(self.base + "/files/check", json={"revision": revision})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_explicit_export_checks_all_three_revisions_and_preserves_legacy_links(self):
        self.assertNotIn("canvas", self.metadata({"revision": 0})["project"])
        blank = self.metadata(self.versions())["project"]["canvas"]
        self.assertEqual(blank["document"]["title"], "自由项目")
        self.assertEqual(blank["assets"], [])
        self.assertEqual(self.client.get("/studio/canvases").json(), [])
        for field in ("canvas_revision", "layout_revision"):
            self.bundle({"revision": 0, field: 0}, 422)

        photo = card("image")
        self.upload(photo)
        self.save([photo], [])
        before_move = self.versions()
        layout = {"positions": {photo["id"]: {"x": 121, "y": 77}}}
        response = self.client.patch(self.path + "/layout", json={**self.rev, "layout": layout})
        self.assertEqual(response.status_code, 200, response.text)
        self.rev = response.json()
        self.bundle(before_move, 409)
        before_edit = self.versions()
        doc = self.client.get(self.path).json()["document"]
        doc["title"] = "新片场"
        changed = self.client.patch(self.path, json={**self.rev, "document": doc, "layout": layout})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.rev = changed.json()
        self.bundle(before_edit, 409)
        self.studio.store.save(self.studio.store.get(self.project), "工作台更新")
        self.bundle(self.versions(), 409)
        self.assertNotIn("canvas", self.metadata({"revision": 0})["project"])
        current = self.metadata(self.versions(1))
        self.assertEqual(current, self.metadata({"revision": 1}))
        self.assertEqual(current["project"]["canvas"]["document"], doc)
        self.assertEqual(current["project"]["canvas"]["layout"]["positions"], layout["positions"])

    def test_repair_deleted_cards_originals_using_the_same_checks_as_export(self):
        photo, movie = card("image"), card("video")
        image = self.upload(photo)
        self.upload(photo)  # Two versions, one content-addressed file.
        info = SimpleNamespace(width=1280, height=720, duration=3, has_audio=False)
        with patch("services.project_media.inspect_clip", return_value=info):
            video = self.upload(movie, "source.mp4", b"original")
        self.save([photo, movie], [])
        self.save([card("text", prompt="studio-clip://" + "f" * 32 + ".mp4")], [])
        before = self.client.get(self.path).json()
        backup = self.bundle(self.versions())
        self.assertEqual(self.check()["verified"], 2)
        root = self.studio.store.path.parent
        path = root / "footage" / self.project / video["key"]
        path.write_bytes(b"modified")
        (root / "references" / self.project / image["key"]).unlink()
        self.bundle(self.versions(), 422)
        audit = self.check()
        self.assertEqual(audit["count"], 2)
        changed, missing = audit["issues"]
        self.assertEqual((changed["label"], changed["status"], changed["sha256"]),
                         ("画布视频", "changed", video["sha256"]))
        self.assertEqual((missing["status"], missing["name"]), ("missing", "references/" + image["key"]))

        def restore(issues, name, data):
            items = [dict(name=row["name"], receipt=row["receipt"]) for row in issues]
            return self.client.post(self.base + "/files/restore",
                                    data={"selection": json.dumps(dict(revision=0, items=items))},
                                    files={"file": (name, data)})

        self.assertEqual(restore([changed], "wrong.mp4", b"unrelated").status_code, 422)
        self.assertEqual(path.read_bytes(), b"modified")
        result = restore(audit["issues"], "backup.zip", backup)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(self.client.get(self.path + "/media/" + video["id"]).content, b"original")
        self.assertEqual(self.client.get(self.path + "/media/" + image["id"]).content, PNG)
        self.assertEqual(self.client.get(self.path).json(), {**before, "project_revision": 1})
        self.assertNotIn("canvas", self.studio.store.get(self.project))
        self.assertFalse(self.check(1)["issues"])
        self.bundle(self.versions(1))

    def test_shared_original_has_one_studio_label_and_requires_matching_digests(self):
        info = SimpleNamespace(width=720, height=1280, duration=3, has_audio=False)
        with patch("services.project_media.inspect_clip", return_value=info):
            added = self.client.post(self.base + "/asset-clips/import?revision=0",
                                     files={"files": ("source.mp4", b"original")})
        self.assertEqual(added.status_code, 200, added.text)
        source, = self.client.get(self.path + "/library").json()
        link = self.client.post(self.path + "/library", json=dict(node_id=card("video")["id"], key=source["key"]))
        self.assertEqual(link.status_code, 200, link.text)
        self.assertEqual(self.check(1)["verified"], 1)
        canvas = self.studio.store.canvas.archive(self.project)
        canvas["assets"][0]["sha256"] = "0" * 64
        with patch.object(self.studio.store.canvas, "archive", return_value=canvas):
            issue, = self.check(1)["issues"]
            self.assertEqual((issue["label"], issue["status"], issue["receipt"]), ("候选短片", "conflict", ""))
            self.bundle({"revision": 1}, 422)
