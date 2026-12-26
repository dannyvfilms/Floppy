"""The dashboard covers both native import trees without counting a page twice."""

import unittest
from unittest.mock import Mock

from scripts.expo_dashboard import Scan, Source


class DashboardTest(unittest.TestCase):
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
