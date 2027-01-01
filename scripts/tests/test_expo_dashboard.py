"""The dashboard covers both native import trees without counting a page twice."""

import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scripts.expo_dashboard import ROOT, Scan, Source, component_evidence, component_reference, component_triage


class DashboardTest(unittest.TestCase):
    def test_component_reference_covers_every_registered_family(self):
        ui = Path(ROOT) / "docs/ui"
        registry = json.loads((ui / "architecture-registry.json").read_text())
        index = json.loads((ui / "design-index.json").read_text())
        profiles = json.loads((ui / "component-comparisons.json").read_text())
        self.assertEqual(set(profiles), set(registry["patterns"]) | set(index["records"]))
        for profile in profiles.values():
            self.assertTrue(all(profile[field] for field in ("web", "ios", "android", "usage", "contracts")))

    def test_coverage_uses_named_revision_and_missing_data_is_unknown(self):
        library = {"entries": [{"id": "action", "rules": [{"id": "C-ACTION"}], "components": []}]}
        source = Mock(spec=Source)
        source.under.return_value = []
        coverage = Mock(spec=Source, label="audit revision")
        coverage.isfile.return_value = False
        component_reference(library, source, coverage)
        self.assertIsNone(library["coverageSource"])
        self.assertEqual(library["entries"][0]["coverage"], [])
        coverage.isfile.return_value = True
        coverage.read.return_value = json.dumps({
            "C-ACTION": {"one primary": {"status": "partial", "parts": {"static": {"status": "enforced"}}}},
        })
        component_reference(library, source, coverage)
        self.assertEqual(library["coverageSource"], "audit revision")
        self.assertEqual(library["entries"][0]["coverage"][0]["status"], "partial")
        self.assertEqual(library["entries"][0]["coverage"][0]["parts"][0]["status"], "enforced")

    def test_capture_requires_review_note_and_revision_for_a_verdict(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "sheet-web.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            (directory / "manifest.json").write_text(json.dumps({"sheet": {
                "web": {"image": "sheet-web.png", "status": "pass", "note": "Title visible"},
                "ios": {"image": "sheet-web.png", "status": "update", "note": "Clipped",
                        "revision": "123abc"},
                "android": {"image": "../sheet-android.png", "status": "pass"},
            }}))
            evidence = component_evidence(directory)["sheet"]
            self.assertEqual(evidence["web"]["status"], "unverified")
            self.assertEqual(evidence["ios"]["status"], "update")
            self.assertNotIn("android", evidence)

    def test_triage_mappings_name_real_owners_and_preview_fixtures(self):
        gallery = (Path(ROOT) / "frontend/ui/InteractionGallery.jsx").read_text()
        for key, advice in component_triage().items():
            owner, symbol = key.split("#")
            pathname = Path(ROOT) / owner
            variants = [item for item in pathname.parent.glob(pathname.stem + ".*")
                        if item.suffix in {".jsx", ".js", ".tsx", ".ts"}]
            self.assertTrue(any(symbol in item.read_text() for item in variants), key)
            self.assertIn(advice["action"], {"formalize", "compare", "infrastructure"})
            self.assertTrue(advice["note"].strip(), key)
            if fixture := advice.get("gallery"):
                self.assertRegex(gallery, r"(?m)^  '?" + re.escape(fixture) + r"'?: \[")

    @patch("scripts.expo_dashboard.git")
    def test_signoffs(self, git):
        source = Mock(spec=Source, ref=None)
        source.read.side_effect = ["export const pages = {\n};", "{}"]
        scan = Scan(source)
        source.read.side_effect = None
        source.read.return_value = (
            "- Sign-off: 2026-11-19, Owner. `ui/A.jsx` `ui/B.jsx` `ui/C.jsx`"
        )
        git.side_effect = [" M ui/C.jsx\0", "2026-11-20", "2026-11-19"]
        records = scan.signoffs()
        self.assertTrue(records["ui/A.jsx"]["stale"])
        self.assertFalse(records["ui/B.jsx"]["stale"])
        self.assertTrue(records["ui/C.jsx"]["stale"])
        self.assertEqual(git.call_args.args[3], "HEAD")

        git.side_effect = RuntimeError("no repository")
        self.assertTrue(all(item["stale"] for item in scan.signoffs().values()))

        source.ref = "latest"
        source.commit = "abc"
        git.side_effect = ["2026-11-20", "2026-11-19", "2026-11-18"]
        committed = scan.signoffs()
        self.assertEqual(records["ui/A.jsx"], committed["ui/A.jsx"])
        self.assertFalse(committed["ui/C.jsx"]["stale"])
        self.assertEqual(git.call_args.args[3], "abc")

    def test_page_variants(self):
        files = {
            "frontend/pages/registry.js": """export const pages = {
  home: { nativeScreen: 'expo/Home.jsx', status: 'shared', webRoute: '/' },
};""",
            "docs/ui/architecture-registry.json": "{}",
            "docs/ui/component-register.md": "",
            "expo/Home.jsx": """import './SheetHost';
import './Screen';
import './Explicit.jsx';
import './Common';""",
            "expo/SheetHost.ios.jsx": "",
            "expo/SheetHost.android.jsx": "import './AndroidChild';",
            "expo/AndroidChild.js": "",
            "expo/Screen.ios.jsx": "",
            "expo/Screen.jsx": "",
            "expo/Explicit.jsx": "",
            "expo/Explicit.android.jsx": "",
            "expo/Common.native.js": "",
            "expo/Common.js": "",
        }
        source = Mock(spec=Source, ref=None, label="fixture")
        source.isfile.side_effect = files.__contains__
        source.read.side_effect = files.__getitem__
        source.under.return_value = []
        scan = Scan(source)
        scan.inventory = Mock(return_value={})
        data = scan.build()
        rows = data["pages"]["home"]["f"]
        both = ["iOS", "Android"]
        expected = {
            "expo/Home.jsx": both,
            "expo/SheetHost.ios.jsx": ["iOS"],
            "expo/SheetHost.android.jsx": ["Android"],
            "expo/AndroidChild.js": ["Android"],
            "expo/Screen.ios.jsx": ["iOS"],
            "expo/Screen.jsx": ["Android"],
            "expo/Explicit.jsx": both,
            "expo/Common.native.js": both,
        }
        self.assertEqual(len(rows), len(expected))
        self.assertEqual({data["files"][i][0]: platforms for i, _, _, platforms in rows}, expected)
        siblings = {row[0]: row[11] for row in data["files"]}
        self.assertEqual(siblings["expo/SheetHost.android.jsx"], ["expo/SheetHost.ios.jsx"])
        self.assertEqual(siblings["expo/SheetHost.ios.jsx"], ["expo/SheetHost.android.jsx"])
        self.assertTrue(all(row[6] == 1 and row[12] == ["home"] for row in data["files"]))

    def test_native_shell_is_separate_from_tab_and_stack(self):
        scan = Scan(Source(None))
        scan.inventory = Mock(return_value={})
        data = scan.build()
        self.assertNotIn("shell", data["pages"])
        for platform, root, frame in (
            ("iOS", "NativeRoot.ios.jsx", "expo/app/surfaces/NativeShell.ios.jsx"),
            ("Android", "NativeRoot.jsx", "frontend/ui/Shell.jsx"),
        ):
            owners = data["shell"][platform]
            self.assertEqual(owners["App frame"], [
                "expo/App.js", "expo/app/surfaces/" + root, "expo/app/surfaces/ShellSlot.jsx", frame,
            ])
            self.assertEqual(owners["Drawer"], ["frontend/ui/Sidebar.jsx"])
            self.assertEqual(owners["Search"], ["expo/app/surfaces/SearchSlot.jsx", "frontend/ui/GlobalSearch.jsx"])
            for key in ("home", "detail"):
                page = data["pages"][key]
                paths = {data["files"][i][0] for i, _, _, platforms in page["f"] if platform in platforms}
                self.assertIn(page["screen"], paths)
                self.assertTrue(paths.isdisjoint(owners["App frame"][:3]))
