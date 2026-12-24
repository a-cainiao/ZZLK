"""Compatibility fixtures: a removed or mismatched tool is never executed."""
from copy import deepcopy
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from test_canvas import PNG, CanvasCase, card, link


class CanvasCompatibilityTests(CanvasCase):
    def test_collapsing_groups_only_revises_layout_and_roundtrips(self):
        group = uuid4().hex
        image, clip = card("image", group=group), card("video", group=group)
        document = dict(title="镜头", nodes=[image, clip], edges=[link(image, clip)], groups={group: "远景"})
        layout = dict(positions={n["id"]: dict(x=i * 400, y=0) for i, n in enumerate((image, clip))})
        first = self.client.patch(self.path, json=dict(**self.rev, document=document, layout=layout))
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(self.client.get(self.path).json()["layout"]["collapsed_groups"], [])
        for invalid in ([group, group], [uuid4().hex]):
            response = self.client.patch(self.path + "/layout", json=dict(
                **first.json(), layout=dict(**layout, collapsed_groups=invalid)))
            self.assertEqual(response.status_code, 422)
        layout["collapsed_groups"] = [group]
        result = self.client.patch(self.path + "/layout", json=dict(**first.json(), layout=layout))
        self.assertEqual(result.json(), dict(revision=1, layout_revision=2))
        self.assertEqual(self.client.get(self.path).json()["layout"]["collapsed_groups"], [group])
        restored = self.roundtrip()
        self.assertEqual(restored["layout"]["collapsed_groups"], [group])
        self.assertEqual(restored["document"]["edges"], document["edges"])

    def roundtrip(self):
        before = self.client.get(self.path).json()
        package = self.client.get(self.base + "/bundle?revision=0")
        self.assertEqual(package.status_code, 200)
        restored = self.client.post("/studio/projects/import", files={"file": ("sample.zip", package.content)})
        self.assertEqual(restored.status_code, 200, restored.text)
        self.project = restored.json()["id"]
        self.base = "/studio/projects/" + self.project
        self.path = self.base + "/canvas"
        result = self.client.get(self.path).json()
        self.rev = dict(revision=result["revision"], layout_revision=result["layout_revision"])
        for key in ("document", "assets", "layout"):
            self.assertEqual(result[key], before[key])
        return result

    def fixture(self):
        from services.canvas_tools import TOOLS
        old = replace(TOOLS["image"], id="photo.fx", version=3)
        src, other = card("image"), card("image")
        fx = card("image", prompt="清晨", tool=old.id, tool_version=3, params={"seed": 854})
        original = self.upload(src)
        second = self.upload(other)
        inputs = [link(src, fx, original), link(other, fx, second)]
        with patch.dict(TOOLS, {old.id: old}):
            self.save([src, other, fx], inputs)
            self.dispatch(*self.preview(fx))
            self.assertEqual(self.wait()["assets"][-1]["tool"], old.id)
            output = self.upload(fx)
            self.save([src, other, fx], inputs)
            current = self.client.get(self.path).json()
            workflow = dict(id=uuid4().hex, title="清晨", nodes=[dict(fx, asset_id=None)], edges=[],
                            positions={fx["id"]: dict(x=0, y=0)})
            current["document"]["templates"].append(workflow)
            self.submit(current, 200)
        return old, output

    def submit(self, state, status=422):
        data = dict(**self.rev, layout=state["layout"], document=state["document"])
        result = self.client.patch(self.path, json=data)
        self.assertEqual(result.status_code, status, result.text)
        if status == 200:
            self.rev = result.json()

    def test_missing_tool_preserves_versions_and_allows_ordinary_downstream(self):
        old, output = self.fixture()
        current = self.roundtrip()
        doc, layout = current["document"], current["layout"]
        src, _, fx = doc["nodes"]
        self.assertEqual(fx["tool_version"], old.version)
        self.assertEqual(fx["params"]["seed"], 854)
        self.assertEqual(self.client.get(self.path + "/media/" + output["id"]).content, PNG)
        self.assertIn("只读", self.preview(fx, status=422)[1]["detail"])
        group = uuid4().hex
        doc["groups"][group] = "原图"
        fx["group"] = src["group"] = group
        layout["positions"][fx["id"]]["x"] += 200
        clip = card("video", prompt="向前")
        doc["nodes"].append(clip)
        doc["edges"].append(link(fx, clip, output))
        layout["positions"][clip["id"]] = dict(x=1040, y=400)
        self.submit(current, 200)
        request, quote = self.preview(clip)
        self.assertEqual(quote["inputs"], [output["id"]])
        self.dispatch(request, quote)
        self.assertEqual(self.wait()["assets"][-1]["origin"], "mock")
        doc["edges"].pop()
        self.submit(current, 200)
        self.roundtrip()

    def test_version_mismatch_locks_card_wires_template_and_history(self):
        from services.canvas_tools import TOOLS
        old, _ = self.fixture()
        with patch.dict(TOOLS, {old.id: replace(old, version=4)}):
            state = self.roundtrip()
            doc = state["document"]
            original = doc["nodes"][-1]
            self.assertIn("只读", self.preview(original, status=422)[1]["detail"])
            result = self.client.post(self.path + "/media", params={"node_id": original["id"]},
                                      files={"file": ("new.png", PNG)})
            self.assertEqual(result.status_code, 422)
            self.assertEqual(self.client.get(self.path + "/history").json()["assets"], state["assets"])
            for change in (dict(title="替换"), dict(tool="image", tool_version=1), dict(tool_version=4),
                           dict(prompt="修改"), dict(params={"seed": 1}), dict(asset_id=None)):
                altered = deepcopy(state)
                altered["document"]["nodes"][-1].update(change)
                self.submit(altered)
            for change in (dict(edges=[]), dict(edges=doc["edges"][::-1]), dict(templates=[]),
                           dict(templates=[dict(doc["templates"][0], title="替换")])):
                self.submit(dict(state, document=dict(doc, **change)))
            removed = deepcopy(state)
            removed["document"]["nodes"].pop()
            removed["document"]["edges"].clear()
            del removed["layout"]["positions"][original["id"]]
            self.submit(removed)
            self.assertEqual(self.client.get(self.path).json()["document"], doc)
            # A matching, installed tool with the same ID still works in this document.
            live = card("image", tool=old.id, tool_version=4, prompt="日出")
            doc["nodes"].append(live)
            state["layout"]["positions"][live["id"]] = dict(x=600, y=0)
            self.submit(state, 200)
            self.dispatch(*self.preview(live))
            self.assertEqual(self.wait()["assets"][-1]["tool_version"], 4)

    def test_opaque_params_are_inert_and_archive_still_checks_media_and_references(self):
        from services.canvas_store import CanvasArchive
        self.fixture()
        good = self.studio.store.canvas.archive(self.project)
        for values in (dict(params={"script": "unused"}), dict(params={"api_key": "unused"}),
                       dict(params={"graph": {}}), dict(params={"seed": 2**53}),
                       dict(params={"note": "a" * 6001}), dict(tool="../x"), dict(tool="__proto__")):
            bad = deepcopy(good)
            bad["document"]["nodes"][-1].update(values)
            with self.assertRaises(ValueError):
                CanvasArchive.model_validate(bad)
        for values in (dict(inputs=[uuid4().hex]), dict(key="invalid"), dict(id=good["assets"][0]["id"])):
            bad = deepcopy(good)
            bad["assets"][-2].update(values)
            with self.assertRaises(ValueError):
                CanvasArchive.model_validate(bad)
        bad = deepcopy(good)
        bad["document"]["edges"][0]["asset_id"] = uuid4().hex
        with self.assertRaises(ValueError):
            CanvasArchive.model_validate(bad)
        self.assertEqual(self.client.get(self.path).json()["document"], good["document"])
