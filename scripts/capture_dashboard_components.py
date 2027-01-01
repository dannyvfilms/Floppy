"""Capture real component fixtures in the browser and selected Expo devices."""

import argparse
import json
import os
import subprocess
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from expo_dashboard import OUT, ROOT, component_triage

ROOT = Path(ROOT)
DEVICES = {
    'ios': ('FLOPPY_IOS_ONLY', '-ios-'),
    'android': ('FLOPPY_ANDROID_ONLY', '-android-'),
}
OPENED = {'sheet': 'Three sessions this month', 'confirmation': 'Delete Weekend watchlist?',
          'tracking': 'Track Census Show', 'gap-menu-details': 'Search genres',
          'gap-progress-dialog': 'Watching progress',
          'gap-list-membership': 'Census Show lists', 'gap-list-editor': 'Edit List',
          'gap-tag-assignment': 'Tags'}


@contextmanager
def preview_controller(port):
    condition = threading.Condition()
    requested = {}
    observed = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlsplit(self.path)
            platform = url.path.removeprefix('/component/')
            if platform not in DEVICES:
                self.send_error(404)
                return
            with condition:
                observed[platform] = parse_qs(url.query).get('visible', [''])[0]
                condition.notify_all()
                next_family = requested.get(platform, observed[platform])
            self.send_response(200)
            self.end_headers()
            self.wfile.write(next_family.encode())

        def log_message(self, *_args):
            pass

    def select(platform, family):
        with condition:
            requested[platform] = family
            if not condition.wait_for(lambda: observed.get(platform) == family, timeout=30):
                raise TimeoutError(f'{platform} preview did not acknowledge {family}')

    with ThreadingHTTPServer(('127.0.0.1', port), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield select
        finally:
            server.shutdown()
            thread.join()


def save_manifest(output, result, family, platform, filename, source, revision):
    result.setdefault(family, {})[platform] = {
        'image': filename, 'source': source, 'revision': revision,
        'scenario': 'Opened preview' if family in OPENED else 'Default dark gallery preview',
        'status': 'unverified',
    }
    path = output / 'manifest.json'
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(result, indent=2) + '\n')
    temporary.replace(path)


def capture_browser(output, result, families, revision, channel):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=channel)
        page = browser.new_page(viewport={'width': 430, 'height': 932})
        page.on('pageerror', lambda error: print(f'Gallery error: {error}', flush=True))
        page.goto(Path(OUT).as_uri() + '#action')
        page.wait_for_function("Boolean(document.querySelector('#gallery').contentWindow?.showFamily)")
        # Keep the preview viewport stable so anchored controls and opened
        # sheets aren't clipped by the previous example's content height.
        page.evaluate("""() => {
            window.galleryHeight = () => {};
            document.querySelector('#gallery').style.height = '680px';
        }""")
        frame = page.frame_locator('#gallery')
        for family in families:
            print(f'web {family}', flush=True)
            page.evaluate(
                """([family, opened]) => document.querySelector('#gallery')
                    .contentWindow.showFamily(family, 'dark', opened)""",
                [family, family in OPENED],
            )
            frame.locator('#gallery > div').wait_for()
            if family in OPENED:
                frame.get_by_text(OPENED[family], exact=True).wait_for()
                target = page.locator('#gallery')
            else:
                target = frame.locator('#gallery')
            filename = family + '-web.png'
            target.screenshot(path=output / filename, animations='disabled')
            save_manifest(output, result, family, 'web', filename, 'Chrome · 430 CSS px viewport', revision)


def capture_native(output, result, families, revision, port, devices):
    with preview_controller(port) as select:
        for platform, device in devices.items():
            for family in families:
                select(platform, family)
                capture = 'component-' + family
                variable, suffix = DEVICES[platform]
                if platform == 'android':
                    subprocess.run(['adb', '-s', device, 'reverse', f'tcp:{port}', f'tcp:{port}'], check=True)
                device_env = dict(os.environ)
                for target, _ in DEVICES.values():
                    device_env.pop(target, None)
                device_env[variable] = device
                subprocess.run([ROOT / 'scripts/native_shots.sh', capture], check=True, env=device_env)
                folder = ROOT / '.floppy/review-shots' / capture
                frame, = folder.glob(capture + suffix + '*.png')
                filename = family + '-' + platform + '.png'
                (output / filename).write_bytes(frame.read_bytes())
                model = 'iOS Simulator' if platform == 'ios' else 'Android emulator'
                save_manifest(output, result, family, platform, filename, model, revision)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--web', action='store_true', help='capture the generated dashboard using Playwright')
    parser.add_argument('--browser-channel', default='chrome')
    parser.add_argument('--ios', metavar='UDID')
    parser.add_argument('--android', metavar='SERIAL')
    parser.add_argument('--port', type=int, default=8265, help='loopback port shared with the Expo preview')
    parser.add_argument('--output', type=Path, default=ROOT / '.floppy/component-evidence')
    parser.add_argument('--family', action='append', help='capture only these families or unregistered fixtures')
    args = parser.parse_args()
    devices = {name: device for name in DEVICES if (device := getattr(args, name))}
    if not devices and not args.web:
        parser.error('choose --web, --ios or --android')
    index = json.loads((ROOT / 'docs/ui/design-index.json').read_text())
    fixtures = {}
    for advice in component_triage().values():
        if 'gallery' in advice:
            fixtures.setdefault(advice['gallery'], set()).update(advice.get('platforms', ('web', *DEVICES)))
    known = list(dict.fromkeys([*index['families'], *index['records'], *fixtures]))
    families = args.family or known
    if set(families) - set(known):
        parser.error('unknown family')
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    manifest = output / 'manifest.json'
    result = json.loads(manifest.read_text()) if manifest.is_file() else {}
    revision = subprocess.check_output(['git', 'rev-parse', '--short', 'HEAD'], cwd=ROOT, text=True).strip()
    if subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT, text=True):
        revision += ' + worktree'
    web_families = [family for family in families if family not in fixtures or 'web' in fixtures[family]]
    if args.web and web_families:
        capture_browser(output, result, web_families, revision, args.browser_channel)
    if devices:
        capture_native(output, result, families, revision, args.port, devices)


if __name__ == '__main__':
    main()
