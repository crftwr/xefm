"""The graph scenes' precompiled bundle (xefm/assets/shaders/bundle.zip) holds every
stage a platform asks for: XeFM Pocket and a packaged Windows app have no
shader tools, so a stage missing there is a scene that never draws."""

import json
import os
import tempfile
import unittest
import zipfile

from puikit import shaderc

from xefm import background_graph


class Bundle(unittest.TestCase):

    def test_the_bundle_holds_every_stage_the_scenes_ask_for(self):
        if not os.path.exists(background_graph.BUNDLE):
            # Made by the builds that ship it, not committed.
            self.skipTest("no bundle: make shader-bundle")
        self.assertIn("earth (Pocket)", [k for k, _ in background_graph.bundled_graphs()])
        self.assertEqual(background_graph.missing_stages(background_graph.BUNDLE,
                                                         shaderc.TARGETS), [],
                         "rerun: make shader-bundle")

    def test_a_bundle_that_lacks_a_target_or_is_not_one_is_told(self):
        if not os.path.exists(background_graph.BUNDLE):
            self.skipTest("no bundle: make shader-bundle")
        with tempfile.TemporaryDirectory() as tmp:
            bad = os.path.join(tmp, "bad.zip")
            with open(bad, "wb") as f:
                f.write(b"not a zip")
            self.assertIn("not a shader bundle", background_graph.missing_stages(bad, ("hlsl",))[0])
            one = os.path.join(tmp, "essl.zip")
            with zipfile.ZipFile(background_graph.BUNDLE) as src, \
                    zipfile.ZipFile(one, "w") as dst:
                index = json.loads(src.read("index.json"))
                for e in index["stages"].values():
                    e["targets"] = ["essl"]
                dst.writestr("index.json", json.dumps(index))
            self.assertEqual(background_graph.missing_stages(one, ("essl",)), [])
            self.assertTrue(background_graph.missing_stages(one, ("hlsl",)))

    def test_it_is_loaded_once(self):
        first = background_graph.load_bundle()
        self.assertEqual(first > 0, os.path.exists(background_graph.BUNDLE))
        self.assertEqual(background_graph.load_bundle(), first)
