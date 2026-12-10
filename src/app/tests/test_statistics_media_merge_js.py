import shutil
import subprocess
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class StatsMediaMergeSelfcheckTests(SimpleTestCase):
    """Runs the browser-side merge helpers' assert script under Node."""

    def test_selfcheck_passes(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")

        script = (
            Path(settings.STATICFILES_DIRS[0])
            / "js"
            / "stats-media-merge.selfcheck.mjs"
        )
        result = subprocess.run(  # noqa: S603  # fixed argv, no user input
            [node, str(script)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertIn("selfcheck passed", result.stdout)

    def test_cached_english_weekday_uses_current_interface_language(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        source = Path(settings.STATICFILES_DIRS[0]) / "js" / "date-range.js"
        script = """
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const document = {documentElement: {lang: 'es'}};
const context = {document, window: {}, gettext: value => value,
  StatsMediaMerge: {mergeSummary: () => ({most_active_day: 'Friday'})}};
vm.createContext(context);
const source = fs.readFileSync(process.argv[1], 'utf8');
vm.runInContext(source, context);
vm.runInContext(source, context); // Boosted body swaps execute the script again.
const picker = context.window.dateRangePicker();
assert.equal(picker.currentTypeSummary.most_active_day_label, 'viernes');
assert.equal(picker.currentTypeSummary.most_active_day, 'Friday');
document.documentElement.lang = 'en';
assert.equal(picker.currentTypeSummary.most_active_day_label, 'Friday');
"""
        result = subprocess.run(  # noqa: S603  # fixed script and repository asset
            [node, "-e", script, str(source)], capture_output=True, text=True,
            timeout=10, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])

    def test_refresh_indicator_tracks_background_after_current_range_is_ready(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        source = Path(settings.STATICFILES_DIRS[0]) / "js" / "date-range.js"
        script = """
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
let status = {is_refreshing: false, background_refreshing: true};
let scheduled = 0;
const context = {window: {dispatchEvent() {}}, document: {}, gettext: x => x,
  URLSearchParams, CustomEvent: class {}, console,
  fetch: async () => ({ok: true, json: async () => status}),
  setTimeout: () => ++scheduled, clearTimeout() {}};
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), context);
(async () => {
  const picker = context.window.dateRangePicker();
  await picker.pollRefreshStatus();
  assert.equal(picker.refreshing, true);
  assert.equal(scheduled, 1);
  status = {is_refreshing: false, background_refreshing: false};
  await picker.pollRefreshStatus();
  assert.equal(picker.refreshing, false);
  picker.destroy();
})().catch(e => { console.error(e); process.exitCode = 1; });
"""
        result = subprocess.run(  # noqa: S603  # fixed script and repository asset
            [node, "-e", script, str(source)], capture_output=True, text=True,
            timeout=10, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
