#!/usr/bin/env python3
"""Expo build dashboard: page -> component tree with native, sharing and sign-off status.

    python3 scripts/expo_dashboard.py --serve    # live view of branch `latest` at http://127.0.0.1:8765
    python3 scripts/expo_dashboard.py            # write .floppy/expo-dashboard.html and open it
    python3 scripts/expo_dashboard.py --ref X    # another branch, tag or commit
    python3 scripts/expo_dashboard.py --worktree # the files on disk in this checkout instead of a ref
    python3 scripts/expo_dashboard.py --fetch    # `git fetch` the ref's remote at most once a minute first

Reads the code (imports and JSX under expo/ and frontend/), the page registry
(frontend/pages/registry.js), docs/ui/architecture-registry.json (agent-recorded verification)
and docs/ui/component-register.md (owner sign-off). A file counts as signed off when a
`- Sign-off:` line in the register lists it; the format is in docs/ui/expo-dashboard.md.
Requires Node and the repository's locked npm dependencies.
"""
import argparse, base64, collections, html, http.server, json, os, re, subprocess, sys, threading, time, webbrowser
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'expo_dashboard.template.html')
OUT = os.path.join(ROOT, '.floppy', 'expo-dashboard.html')

LABELS = dict(home='Home', discover='Discover', library='Library', search='Search', detail='Detail', people='People', music='Music', collection='Collection', lists='Lists', listDetail='List detail', tags='Tags', history='History', statistics='Statistics', calendar='Release calendar', settings='Settings shell', settingsAccount='Account', settingsPreferences='Preferences', settingsNotifications='Notifications', settingsAppearance='Appearance', settingsCards='Media cards', settingsHome='Home screen', settingsData='Data management', settingsAccess='Access & tokens', settingsUsers='Users', settingsSidebar='Sidebar', settingsAbout='About', settingsAdvanced='Advanced', providers='Providers', providerDetail='Provider detail', auth='Sign in', onboarding='Onboarding', errors='Errors & API docs', connections='Connections', metadataReview='Metadata review', utilities='Utilities')
GROUPS = [('Browse', ['home', 'discover', 'library', 'search', 'detail', 'people', 'music']), ('Collections', ['collection', 'lists', 'listDetail', 'tags']), ('Activity', ['history', 'statistics', 'calendar']), ('Settings', ['settings', 'settingsAccount', 'settingsPreferences', 'settingsNotifications', 'settingsAppearance', 'settingsCards', 'settingsHome', 'settingsData', 'settingsAccess', 'settingsUsers', 'settingsSidebar', 'settingsAbout', 'settingsAdvanced']), ('Account & setup', ['auth', 'onboarding', 'providers', 'providerDetail', 'connections', 'metadataReview', 'utilities', 'errors'])]
EXTS_W = ['.web.jsx', '.web.js', '.jsx', '.js', '.mjs', '.tsx', '.ts']
SRC_EXT = re.compile(r'\.(jsx?|mjs|tsx?)$')
VARIANT = re.compile(r'\.(native|ios|android|web)(?=\.\w+$)')
IMPORT = re.compile(r"(?:import|export)\s[^'\"]*?from\s*['\"]([^'\"]+)['\"]|import\s*['\"]([^'\"]+)['\"]|require\(\s*['\"]([^'\"]+)['\"]\s*\)|import\(\s*['\"]([^'\"]+)['\"]\s*\)", re.S)


def git(*args, text=True):
    out = subprocess.run(['git', '-C', ROOT, *args], capture_output=True, text=text)
    if out.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {(out.stderr if text else out.stderr.decode()).strip()}")
    return out.stdout


class Source:
    """Files of a git ref (blob contents cached by sha, so a rescan only reads what changed) or of the checkout."""
    blobs = {}

    def __init__(self, ref):
        self.ref = ref
        if ref:
            self.commit = git('rev-parse', '--verify', ref + '^{commit}').strip()
            self.index = {}
            for line in git('ls-tree', '-r', '-z', self.commit).split('\0'):
                if line:
                    meta, path = line.split('\t', 1)
                    self.index[path] = meta.split()[2]
            info = git('log', '-1', '--format=%h|%cd|%s', '--date=format:%b %d %H:%M', self.commit).strip().split('|', 2)
            self.label = f'{ref} @ {info[0]} ({info[1]}) {info[2][:70]}'
        else:
            self.commit = 'worktree'
            self.index = None
            self.label = 'working tree of this checkout (uncommitted changes included)'

    def isfile(self, path):
        return path in self.index if self.ref else os.path.isfile(os.path.join(ROOT, path))

    def read(self, path):
        if not self.ref:
            with open(os.path.join(ROOT, path), errors='ignore') as stream:
                return stream.read()
        sha = self.index[path]
        if sha not in Source.blobs:
            Source.blobs[sha] = Source.cat(sha)
        return Source.blobs[sha]

    batch = None
    lock = threading.Lock()

    @staticmethod
    def cat(sha):
        """One long-lived `git cat-file --batch` process: a cold scan reads ~300 blobs in well under a second."""
        with Source.lock:
            if Source.batch is None or Source.batch.poll() is not None:
                Source.batch = subprocess.Popen(['git', '-C', ROOT, 'cat-file', '--batch'], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            Source.batch.stdin.write(sha.encode() + b'\n')
            Source.batch.stdin.flush()
            header = Source.batch.stdout.readline().split()
            size = int(header[2])
            body = Source.batch.stdout.read(size)
            Source.batch.stdout.read(1)
            return body.decode('utf-8', 'ignore')

    def under(self, prefix):
        if self.ref:
            return [p for p in self.index if p.startswith(prefix)]
        return [os.path.relpath(os.path.join(dp, n), ROOT) for dp, _, fs in os.walk(os.path.join(ROOT, prefix)) for n in fs]


def stem_of(path):
    return SRC_EXT.sub('', VARIANT.sub('', path))


def load_pages(source):
    src = source.read('frontend/pages/registry.js')
    body = src.split('export const pages = {')[1].split('\n};')[0]
    pages = []
    for entry in re.split(r"\n  (?=\w+: \{)", '\n' + body):
        entry = entry.strip()
        if not entry:
            continue
        page = {'key': entry.split(':')[0]}
        for k in ['id', 'webRoute', 'nativeScreen', 'nativeAdapter', 'view', 'webAdapter', 'status']:
            m = re.search(r"\b%s:\s*(?:'([^']*)'|null)" % k, entry)
            if m:
                page[k] = m.group(1)
        pages.append(page)
    return pages


def component_gallery_candidates():
    """Explicit reusable fixtures for unregistered exports."""
    return {
        'frontend/ui/TextField.jsx#TextField': 'gap-text-field',
        'frontend/settings/SettingsCard.jsx#SettingsCard': 'gap-settings-card',
        'frontend/ui/GroupedRows.jsx#ExpandableRow': 'gap-expandable-row',
        'frontend/ui/ProgressBar.jsx#ProgressBar': 'gap-progress-bar',
        'frontend/ui/controls/Tooltip.jsx#Tooltip': 'gap-tooltip',
        'frontend/ui/CopyField.jsx#CopyField': 'gap-copy-field',
        'frontend/ui/RatingSheet.jsx#RatingSheet': 'sheet',
        'frontend/ui/StatisticsToolbar.jsx#ToolbarMenu': 'toolbar',
    }


def component_reference(library, source, coverage_source):
    """Attach current design guidance and separate, revision-labelled rule evidence."""
    with open(os.path.join(ROOT, 'docs/ui/component-comparisons.json')) as stream:
        profiles = json.load(stream)
    ledger_path = 'docs/ui/rule-coverage.json'
    ledger = json.loads(coverage_source.read(ledger_path)) if coverage_source.isfile(ledger_path) else {}
    claimed = set()
    for entry in library['entries']:
        profile = profiles.get(entry['id'], {})
        entry['comparison'] = profile
        ids = dict.fromkeys([*(rule['id'] for rule in entry['rules']), *profile.get('contracts', [])])
        entry['coverage'] = [
            dict(contract=contract, text=rule, status=record['status'], check=record.get('check', ''),
                 violations=record.get('violations', []),
                 parts=[dict(name=name, **part) for name, part in record.get('parts', {}).items()])
            for contract in ids for rule, record in ledger.get(contract, {}).items()
        ]
        for component in entry['components']:
            stem = stem_of(component['owner'])
            variants = [path for path in _VARIANTS(stem) if source.isfile(path)]
            component['variants'] = variants
            claimed.update(variants)
    candidate_galleries = component_gallery_candidates()
    for candidate in library.get('unruled', []):
        stem = stem_of(candidate['owner'])
        candidate['variants'] = [path for path in _VARIANTS(stem) if source.isfile(path)]
        candidate['id'] = candidate['owner'] + '#' + candidate['name']
        candidate['gallery'] = candidate_galleries.get(candidate['id'])
        claimed.update(candidate['variants'])
    library['coverageSource'] = coverage_source.label if ledger else None
    library['uncatalogued'] = sorted(
        path for folder in ('frontend/ui/', 'expo/app/components/') for path in source.under(folder)
        if path not in claimed and not re.search(r'\.(test|spec)\.|/__tests__/', path)
        and SRC_EXT.search(path)
        and re.search(r'\bexport\s+(?:default\s+)?(?:function|class|const)\s+[A-Z][A-Za-z0-9]+\b', source.read(path))
    )
    return library


def component_evidence(directory):
    """Load a local screenshot manifest without reading references outside its directory."""
    root = Path(directory).resolve()
    path = root / 'manifest.json'
    if not path.is_file():
        return {}
    supplied = json.loads(path.read_text())
    if not isinstance(supplied, dict):
        raise ValueError('Component screenshot manifest must be keyed by family.')
    evidence = {}
    for key, platforms in supplied.items():
        if not isinstance(platforms, dict):
            continue
        for platform in ('web', 'ios', 'android'):
            item = platforms.get(platform)
            if not isinstance(item, dict):
                continue
            image = item.get('image', '')
            if not isinstance(image, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]*\.png', image):
                continue
            file = root / image
            if file.is_symlink() or not file.is_file():
                continue
            payload = file.read_bytes()
            if not payload.startswith(b'\x89PNG\r\n\x1a\n'):
                continue
            status = item.get('status')
            note = item.get('note') if isinstance(item.get('note'), str) else ''
            if status not in ('pass', 'update') or not note.strip() or not item.get('revision'):
                status = 'unverified'
            evidence.setdefault(key, {})[platform] = {
                'image': 'data:image/png;base64,' + base64.b64encode(payload).decode('ascii'),
                'status': status, 'note': note, 'source': item.get('source', ''),
                'revision': item.get('revision', ''), 'scenario': item.get('scenario', ''),
            }
    return evidence


class Scan:
    def __init__(self, source):
        self.src = source
        self.pages = load_pages(source)
        self.cache = {}
        self.stop = {p['nativeScreen'] for p in self.pages}
        registry = json.loads(source.read('docs/ui/architecture-registry.json'))
        self.reg = {}
        for section in ('universal', 'platform', 'logic'):
            for path, v in registry.get(section, {}).items():
                self.reg[path] = v

    def signoffs(self):
        """`- Sign-off:` lines of the component register: date, who, covered files, per-platform evidence."""
        out = {}
        for m in re.finditer(r'^- Sign-off:\s*(.+)$', self.src.read('docs/ui/component-register.md'), re.M):
            line = m.group(1)
            date = re.search(r'\d{4}-\d{2}-\d{2}', line)
            who = re.search(r'\d{4}-\d{2}-\d{2},\s*([^.`]+?)\.', line)
            evidence = ' · '.join(f'{k}: {v.strip()}' for k, v in re.findall(r'\b(Web|iOS|Android):\s*([^.]+)\.', line))
            for f in re.findall(r'`([^`\s]+/[^`\s]+\.(?:jsx?|mjs|tsx?))`', line):
                if f not in out or (date and date.group(0) >= (out[f]['date'] or '')):
                    out[f] = dict(by=who.group(1) if who else '', date=date.group(0) if date else '', note=evidence)
        if not out:
            return out
        dirty = set()
        if not self.src.ref:
            try:
                status = git('status', '--porcelain=v1', '-z', '--no-renames', '--', *out)
            except (FileNotFoundError, RuntimeError):
                # An exported checkout has no history to corroborate the register.
                for record in out.values():
                    record.update(stale=True, changed='(history unavailable)')
                return out
            dirty = {entry[3:] for entry in status.split('\0') if entry}
        for path, record in out.items():
            if path in dirty:
                record.update(stale=True, changed='in this checkout')
            elif record['date'] and self.src.isfile(path):
                ref = self.src.commit if self.src.ref else 'HEAD'
                last = git('log', '-1', '--format=%cs', ref, '--', path).strip()
                record.update(stale=last > record['date'], changed=last)
        return out

    def resolve(self, frm, spec, plat):
        if not spec.startswith('.'):
            return None
        base = os.path.normpath(os.path.join(os.path.dirname(frm), spec))
        if SRC_EXT.search(base) and self.src.isfile(base):  # an explicit extension names that exact file (how .native wrappers import their shared base)
            return base
        if plat in ('ios', 'android'):
            exts = ['.' + platform + ext for platform in (plat, 'native') for ext in ('.tsx', '.ts', '.jsx', '.js')]
            exts += ['.tsx', '.ts', '.jsx', '.js', '.mjs']
        else:
            exts = EXTS_W
        for e in exts:
            if self.src.isfile(base + e):
                return base + e
        for e in exts:
            if self.src.isfile(os.path.join(base, 'index' + e)):
                return os.path.join(base, 'index' + e)
        return None

    def info(self, f):
        if f in self.cache:
            return self.cache[f]
        raw = self.src.read(f)
        specs = [next(g for g in m.groups() if g) for m in IMPORT.finditer(raw)]
        external = {s for s in specs if not s.startswith('.')}
        t = re.sub(r'/\*.*?\*/', '', raw, flags=re.S)
        t = re.sub(r'(?m)^\s*//.*$', '', t)
        loc = sum(1 for l in t.split('\n') if l.strip())
        rn = any(s == 'react-native' or s.startswith('react-native-svg') for s in external)
        dom = bool(re.search(r"className\s*=|dangerouslySetInnerHTML|<(div|span|button|a|img|input|ul|li|section|p|h[1-6]|form|label|select|table|tr|td|svg|path|nav|header|footer|textarea)[\s>/]", t)) or bool(re.search(r"\b(document|window|localStorage)\.", t))
        jsx = bool(re.search(r"</?[A-Za-z][\w.]*[\s/>]", t)) and f.endswith('x')
        if f.endswith('.test.mjs'):
            kind = 'test'
        elif not jsx:
            kind = 'logic'
        elif rn and not dom:
            kind = 'rn'
        elif dom and not rn:
            kind = 'dom'
        elif rn and dom:
            kind = 'mixed'
        else:
            kind = 'neutral'
        self.cache[f] = dict(specs=specs, loc=loc, kind=kind)
        return self.cache[f]

    def closure(self, roots, plat):
        seen = {}
        queue = [(r, None, 0) for r in roots if r]
        while queue:
            f, parent, depth = queue.pop(0)
            if f in seen:
                continue
            seen[f] = (parent, depth)
            if f in self.stop and f not in roots:
                continue
            for s in self.info(f)['specs']:
                r = self.resolve(f, s, plat)
                if r and r not in seen and 'node_modules' not in r and not r.endswith('.test.mjs'):
                    queue.append((r, f, depth + 1))
        return seen

    def entry(self, f):
        return self.reg.get(f) or self.reg.get(stem_of(f) + '.jsx') or self.reg.get(stem_of(f) + '.js')

    def shell(self):
        """Trace the app frame independently of the screens mounted inside it."""
        app = 'expo/App.js'
        if not self.src.isfile(app):
            return {}
        owners = {}
        for platform in ('iOS', 'Android'):
            # ShellSlot imports both frames but renders only one for ordinary screens.
            frame = 'NativeShell' if platform == 'iOS' else 'Shell'
            paths = {'App': app}
            for parent, children in (
                ('App', ('NativeRoot', 'ShellSlot')),
                ('ShellSlot', (frame, 'Sidebar', 'SearchSlot')),
                ('SearchSlot', ('GlobalSearch',)),
            ):
                if parent not in paths:
                    continue
                for spec in self.info(paths[parent])['specs']:
                    path = self.resolve(paths[parent], spec, platform.lower())
                    if path and (name := os.path.basename(stem_of(path))) in children:
                        paths[name] = path
            owners[platform] = {
                label: [paths.get(name, name + ' (import not found)') for name in names]
                for label, names in (
                    ('App frame', ('App', 'NativeRoot', 'ShellSlot', frame)),
                    ('Drawer', ('Sidebar',)),
                    ('Search', ('SearchSlot', 'GlobalSearch')),
                )
            }
        return owners

    def inventory(self):
        """Count source occurrences once even when a file serves several screens."""
        from ui_template_controls import Controls

        # Run this checkout's policy. A historical ref provides data, never
        # executable code. Do not return JSX, attributes or template contents.
        paths = {
            p for root in ('frontend/', 'expo/app/') for p in self.src.under(root)
            if re.search(r'\.[mc]?[jt]sx?$', p)
            and not re.search(r'\.(test|spec)\.|/__tests__/', p)
        }
        paths.add('expo/App.js')
        sources = {p: self.src.read(p) for p in sorted(paths) if self.src.isfile(p)}
        result = subprocess.run(
            ['node', 'scripts/ui_patterns.mjs', '--inventory'], cwd=ROOT,
            input=json.dumps(sources), text=True, capture_output=True, check=False,
        )
        if result.returncode:
            raise RuntimeError('Interaction scan failed. Check npm ci and the reported file. ' + result.stderr[:750])
        report = json.loads(result.stdout)
        patterns = report['patterns']
        components = subprocess.run(
            ['node', 'scripts/ui_library.mjs'], cwd=ROOT,
            input=json.dumps(sources), text=True, capture_output=True, check=False,
        )
        if components.returncode:
            raise RuntimeError('Component scan failed. ' + components.stderr[:750])
        records = report['files']
        reach = collections.defaultdict(lambda: collections.defaultdict(set))
        for page in self.pages:
            for platform, paths in page['native'].items():
                for path in paths:
                    reach[path][platform].add(page['key'])
            adapter = page.get('webAdapter')
            if adapter and self.src.isfile(adapter):
                for path in self.closure([adapter], 'w'):
                    reach[path]['Web'].add(page['key'])

        mapped = {}
        register = None
        for line in self.src.read('docs/ui/source-map.md').splitlines():
            match = re.fullmatch(r'## ([A-Z0-9_-]+)', line)
            if match:
                register = match[1]
            lead = re.match(r'^- ((?:`[^`]+`(?:, | and )?)+)', line)
            if register and lead:
                for path in re.findall(r'`([^`]+)`', lead[1]):
                    mapped[path] = register

        parents = collections.defaultdict(set)
        for path in sorted(self.src.under('src/templates/')):
            if not path.endswith('.html'):
                continue
            parser = Controls()
            template = self.src.read(path)
            for child in re.findall(r'''{%\s*(?:include|extends)\s+['"]([^'"]+)['"]''', template):
                parents['src/templates/' + child].add(path)
            parser.feed(template)
            parser.close()
            records[path] = dict(uses=[], candidates=[], findings=[
                dict(id=family, line=line, reason='server ' + tag.split()[0].strip('<>'))
                for family, line, tag in parser.items
            ])
        owners = collections.defaultdict(set)
        for page in self.pages:
            for root in [*page['roots'], page.get('webAdapter')]:
                if root:
                    register = (self.entry(root) or {}).get('register') or mapped.get(root)
                    if register:
                        owners[register].add(page['key'])
        rows = []
        for path, record in records.items():
            if not (record['uses'] or record['findings'] or record['candidates']):
                continue
            platforms = {key: sorted(value) for key, value in reach[path].items()}
            register = (self.entry(path) or {}).get('register') or mapped.get(path)
            # A Django fallback can have several candidate owners without
            # appearing in the client import graph. Keep that inference explicit.
            ancestors = {path}
            pending = [path]
            while pending:
                for parent in parents.get(pending.pop(), ()):
                    if parent not in ancestors:
                        ancestors.add(parent)
                        pending.append(parent)
            inferred = sorted(owners[register].union(*(owners[mapped.get(parent)] for parent in ancestors))) if not platforms else []
            screens = inferred or sorted({s for group in platforms.values() for s in group})
            layer = ('template' if path.endswith('.html') else 'expo' if path.startswith('expo/')
                     else 'adapter' if '.web.' in path or '.native.' in path or os.path.basename(path).startswith('mount')
                     else 'frontend')
            rows.append(dict(path=path, register=register, inferred=inferred,
                             layer=layer, screens=screens, reach=platforms, **record))
        rows.sort(key=lambda row: (-len(row['findings']), -len(row['screens']), row['path']))
        return dict(scanned=len(records), policy=report['policy'], patterns=patterns, rows=rows,
                    references=report.get('references', {}), library=json.loads(components.stdout),
                    screens=[p['key'] for p in self.pages])


    def build(self):
        web_roots = [p for p in self.src.under('frontend/') if re.match(r"mount.*\.jsx$|.*\.web\.jsx?$|index\.js$", os.path.basename(p))]
        web = self.closure(web_roots, 'w')
        web_stems = {stem_of(f) for f in web}
        settings_screen = 'expo/app/screens/SettingsScreen.jsx'
        for p in self.pages:
            roots = [p.get('nativeAdapter') or p.get('nativeScreen')]
            if p['key'].startswith('settings') and p['key'] != 'settings' and not p.get('nativeAdapter'):
                roots = [p['nativeScreen']] if p['nativeScreen'] != settings_screen else []
            if p.get('view') and self.src.isfile(p['view']) and p['status'] == 'shared':
                roots.append(p['view'])
            p['roots'] = [r for r in roots if r and self.src.isfile(r)]
            p['native'] = {platform: self.closure(p['roots'], platform.lower())
                           for platform in ('iOS', 'Android')}
            # Keep one representative parent per path, even when the two platforms diverge.
            p['closure'] = {}
            for paths in p['native'].values():
                for path, edge in paths.items():
                    p['closure'].setdefault(path, edge)
        signoffs = self.signoffs()
        usage = collections.defaultdict(set)
        for p in self.pages:
            for f in p['closure']:
                usage[f].add(p['key'])
        files, idx = [], {}
        for p in self.pages:
            for f in p['closure']:
                if f in idx or self.info(f)['kind'] == 'test':
                    continue
                i = self.info(f)
                stem = stem_of(f)
                variants = sorted(s for s in _VARIANTS(stem) if self.src.isfile(s) and s != f)
                layer = 'frontend' if f.startswith('frontend/') else next((n for k, n in [('/surfaces/', 'native-surface'), ('/screens/', 'native-screen'), ('/data/', 'native-data'), ('/components/', 'native-component')] if k in f), 'native-app')
                on_web = f in web or stem in web_stems
                if layer == 'frontend':
                    own = 'shared' if on_web or any('.web.' in v for v in variants) else 'shared-native-only'
                else:
                    own = 'native-unique' if len(usage[f]) <= 1 else 'native-reused'
                e = self.entry(f)
                v = e['verification'] if e else None
                idx[f] = len(files)
                files.append([f, i['kind'], i['loc'], layer, own, int(on_web), len(usage[f]), (e or {}).get('register') or '',
                              [v[k]['status'] for k in ('web', 'ios', 'android')] if v else None,
                              [v[k]['evidence'] for k in ('web', 'ios', 'android')] if v else None,
                              (e or {}).get('purpose') or '', variants, sorted(usage[f]), signoffs.get(f)])
        pages = {}
        for p in self.pages:
            pages[p['key']] = dict(label=LABELS.get(p['key'], p['key']), route=p['webRoute'], status=p['status'], serverOwned=not p.get('webAdapter'), screen=p['nativeScreen'], adapter=p.get('nativeAdapter'), view=p.get('view'), webAdapter=p.get('webAdapter'),
                                   f=[[idx[f], d, idx.get(par, -1) if par else -1,
                                       [name for name, paths in p['native'].items() if f in paths]]
                                      for f, (par, d) in p['closure'].items() if f in idx])
        known = {k for _, ks in GROUPS for k in ks}
        groups = [dict(name=n, pages=[k for k in ks if k in pages]) for n, ks in GROUPS]
        extra = [k for k in pages if k not in known]
        if extra:
            groups.append(dict(name='Other', pages=extra))
        return dict(shell=self.shell(), interactions=self.inventory(), generated=__import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M'), source=self.src.label, unplaced=sorted(f for f in signoffs if f not in idx and stem_of(f) not in {stem_of(t) for t in idx}), groups=groups, pages=pages, files=files)


def gallery_document():
    """The live examples, isolated so the app's styles and the dashboard's never mix."""
    def local(path):
        with open(os.path.join(ROOT, path)) as stream:
            return stream.read()

    bundle = subprocess.run([
        os.path.join(ROOT, 'node_modules/.bin/esbuild'), 'frontend/ui/mountInteractionGallery.web.js',
        '--bundle', '--minify', '--jsx=automatic', '--alias:react-native=react-native-web',
        '--resolve-extensions=.web.tsx,.web.ts,.web.jsx,.web.js,.tsx,.ts,.jsx,.js,.json',
        '--define:global=globalThis', '--define:process.env.NODE_ENV="production"',
    ], cwd=ROOT, capture_output=True, text=True, check=False)
    if bundle.returncode:
        raise RuntimeError('Gallery build failed: ' + bundle.stderr[:1000])
    css = local('src/static/css/main.css') + '\n' + local('frontend/ui/controls.css')
    scripts = local('src/static/js/libraries/marked-12.0.2.min.js') + '\n;' + bundle.stdout
    return ('<!doctype html><html lang="en" class="dark"><meta charset="utf-8"><style>' + css
            + 'body{margin:0;background:var(--color-page-bg);color:var(--color-text)}#gallery{padding:24px}'
            + '</style><body><main id="gallery"></main><script>'
            + scripts.replace('</script', '<\\/script') + '</script></body></html>')


def render(data, *, live=False, evidence=None):
    with open(TEMPLATE) as stream:
        template = stream.read()
    return (template.replace('/*LIVE*/false', json.dumps(live))
            .replace('/*GALLERY*/', html.escape(gallery_document(), quote=True))
            .replace('/*DATA*/null', json.dumps(data, separators=(',', ':')).replace('</', '<\\/'))
            .replace('/*EVIDENCE*/{}', json.dumps(evidence or {}, separators=(',', ':')).replace('</', '<\\/')))


_cache = {'key': None, 'data': None, 'fetched': 0.0}


def current(args):
    """Scan the ref (or checkout); a branch that has not moved since the last scan reuses it."""
    ref = None if args.worktree else args.ref
    if ref and args.fetch and time.time() - _cache['fetched'] > 60:
        _cache['fetched'] = time.time()
        remote = git('config', '--get', f'branch.{ref}.remote').strip() or 'origin'
        try:
            git('fetch', '--quiet', remote, ref)
            git('branch', '-f', ref, 'FETCH_HEAD') if git('rev-parse', '--abbrev-ref', 'HEAD').strip() != ref and not _checked_out(ref) else None
        except RuntimeError as e:
            print(f'fetch skipped: {e}', file=sys.stderr)
    source = Source(ref)
    coverage_source = Source(args.coverage_ref) if getattr(args, 'coverage_ref', None) else source
    key = (source.commit, coverage_source.commit) if ref else None
    if key is None or key != _cache['key']:
        data = Scan(source).build()
        component_reference(data['interactions']['library'], source, coverage_source)
        _cache.update(key=key, data=data)
    return _cache['data']


def _checked_out(ref):
    return any(l == f'branch refs/heads/{ref}' for l in git('worktree', 'list', '--porcelain').split('\n'))


def replacement(pattern):
    """The canonical components a candidate should move to."""
    return ', '.join(n for names in pattern['owners'].values() for n in names)


def classify(row, item):
    """Deterministic: the AST proves a rule broke. Heuristic: a raw primitive or Django control that may be legitimate."""
    return 'heuristic' if item.get('reason', '').startswith('server ') or item.get('heuristic') else 'deterministic'


def print_inventory(data, report, args, wanted):
    """Canonical use against competing constructs, by family, with places to act on."""
    families = [args.family] if args.family else sorted(report['patterns'])
    stats = {f: collections.Counter() for f in families}
    matches = []
    for item in report['rows']:
        if args.screen and args.screen not in (item['screens'] or ['unplaced']):
            continue
        if wanted and item['path'] not in wanted:
            continue
        row = item.copy()
        row['findings'] = [*item['findings'], *(dict(v, heuristic=True) for v in item.get('candidates', []))]
        row['uses'] = [v for v in item['uses'] if v['id'] in stats]
        row['findings'] = [dict(v, kind=classify(item, v)) for v in row['findings'] if v['id'] in stats]
        if row['uses'] or row['findings']:
            matches.append(row)
        for v in row['uses']:
            stats[v['id']]['canonical'] += 1
        for v in row['findings']:
            stats[v['id']][v['kind']] += 1
    opportunities = sum(c['deterministic'] + c['heuristic'] for c in stats.values())
    if args.json:
        print(json.dumps(dict(
            source=data['source'], policy=report['policy'], scanned=report['scanned'], references=report.get('references', {}),
            families={f: dict(c, replacement=replacement(report['patterns'][f])) for f, c in stats.items()},
            opportunities=opportunities, rows=matches,
        )))
        return
    scope = f" · {len(wanted)} files requested" if wanted else ''
    print(f"{data['source']} · policy {report['policy']} · {report['scanned']} files scanned{scope}")
    print(f"{'family':14}{'canonical':>10}{'deterministic':>15}{'heuristic':>11}")
    for f in families:
        c = stats[f]
        print(f"{f:14}{c['canonical']:>10}{c['deterministic']:>15}{c['heuristic']:>11}")
    if wanted or args.family or args.screen:
        for row in matches:
            places = ','.join(row['screens']) or 'unplaced'
            if row['inferred']:
                places += ' (register)'
            reach = '/'.join(sorted(row['reach'])) or 'no client reach'
            for v in sorted(row['findings'], key=lambda v: v['line']):
                print(f"{row['path']}:{v['line']}  {v['kind']}  {v['id']}: {v['reason']}  -> {replacement(report['patterns'][v['id']])}  [{places}; {reach}]")
        print(f"{opportunities} modernization opportunities in {sum(1 for r in matches if r['findings'])} files. "
              'Deterministic findings break a rule. Heuristic ones need judgment: a platform implementation can be legitimate. '
              'Families without a detector show 0, which is not compliance.')
    else:
        print('Narrow with --family, --screen, --file PATH or --changed to list locations.')


def print_catalog(data, report, only):
    """What the component library is: owners, platform variants, adapters, and the evidence recorded for them."""
    byfile = {f[0]: f for f in data['files']}
    claimed = set()
    for fam, p in sorted(report['patterns'].items()):
        if only and fam != only:
            continue
        print(f"\n{fam} - {p['use']}")
        print(f"  reference: {report.get('references', {}).get(fam, 'unknown')}")
        for path, names in p['owners'].items():
            claimed.add(path)
            stem = stem_of(path)
            variants = sorted(v for v in _VARIANTS(stem) if v != path and os.path.isfile(os.path.join(ROOT, v)))
            claimed.update(variants)
            row = byfile.get(path)
            evidence = ('web/ios/android ' + '/'.join(row[8])) if row and row[8] else 'no register verification found (unknown)'
            signed = (' · sign-off ' + row[13]['date']) if row and row[13] else ' · no sign-off recorded'
            print(f"  canonical  {path}  [{', '.join(names)}]  {evidence}{signed}")
            for v in variants:
                print(f"    platform variant  {v}")
    if only:
        return
    unclaimed = []
    for root in ('frontend/ui/', 'expo/app/components/'):
        base = os.path.join(ROOT, root)
        for dirpath, _, names in os.walk(base):
            for n in names:
                rel = os.path.relpath(os.path.join(dirpath, n), ROOT)
                if re.search(r'\.jsx$', n) and not re.search(r'\.(test|spec)\.', n) and rel not in claimed:
                    unclaimed.append(rel)
    print(f"\n{len(unclaimed)} shared components are not a canonical owner or variant of one. "
          'Each is a feature composition, adapter, internal helper or a missing canonical candidate; not yet classified:')
    for rel in sorted(unclaimed):
        print('  ' + rel)


def _VARIANTS(stem):
    return [stem + suffix + ext for suffix in ('', '.web', '.native', '.ios', '.android')
            for ext in ('.jsx', '.js', '.tsx', '.ts')]



def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--serve', action='store_true', help='serve a live view on localhost; the page re-checks every few seconds')
    ap.add_argument('--ref', default='latest', help='branch, tag or commit to read (default: latest)')
    ap.add_argument('--worktree', action='store_true', help='read the files on disk in this checkout instead of a git ref')
    ap.add_argument('--fetch', action='store_true', help='fetch the ref from its remote (at most once a minute) before scanning')
    ap.add_argument('--evidence-dir', default=os.path.join(ROOT, '.floppy', 'component-evidence'),
                    help='load screenshot and visual review evidence from this local directory')
    ap.add_argument('--coverage-ref', help='read rule coverage from a separate local Git ref, labeled in Components')
    ap.add_argument('--port', type=int, default=8765)
    ap.add_argument('--no-open', action='store_true')
    ap.add_argument('--inventory', action='store_true', help='print interaction debt by family instead of opening HTML')
    ap.add_argument('--family', help='filter inventory by canonical family')
    ap.add_argument('--screen', help='filter inventory by page key or unplaced')
    ap.add_argument('--json', action='store_true', help='emit the inventory as JSON')
    ap.add_argument('--file', action='append', default=[], help='only this file (repeatable); lists its opportunities')
    ap.add_argument('--changed', nargs='?', const='origin/latest', metavar='BASE',
                    help='only files changed since BASE (default origin/latest) plus uncommitted edits')
    ap.add_argument('--catalog', action='store_true', help='list each family\'s components, platform variants, evidence and unclassified candidates')
    args = ap.parse_args()
    if args.catalog or args.inventory or args.family or args.screen or args.json or args.file or args.changed:
        data = current(args if args.worktree or args.ref != 'latest' else argparse.Namespace(**{**vars(args), 'worktree': True}))
        report = data['interactions']
        if args.family and args.family not in report['patterns']:
            ap.error('unknown family, choose from ' + ', '.join(report['patterns']))
        if args.screen and args.screen not in {*data['pages'], 'unplaced'}:
            ap.error('unknown screen, choose from ' + ', '.join(data['pages']) + ', unplaced')
        if args.catalog:
            return print_catalog(data, report, args.family)
        wanted = set(args.file)
        if args.changed:
            names = git('diff', '--name-only', args.changed + '...HEAD').split() + git('diff', '--name-only', 'HEAD').split() \
                + git('ls-files', '--others', '--exclude-standard').split()
            wanted |= set(names)
        return print_inventory(data, report, args, wanted)
    if not args.serve:
        data = current(args)
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        open(OUT, 'w').write(render(data, evidence=component_evidence(args.evidence_dir)))
        signed = sum(1 for f in data['files'] if f[13] and not f[13].get('stale'))
        print(f"{OUT}\n{data['source']}\n{len(data['pages'])} pages, {len(data['files'])} files, {signed} signed off")
        if not args.no_open:
            webbrowser.open('file://' + OUT)
        return

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            try:
                data = current(args)
                is_json = self.path.startswith('/data.json')
                body, ctype = (json.dumps(data) if is_json else render(data, live=True, evidence=component_evidence(args.evidence_dir))).encode(), 'application/json' if is_json else 'text/html; charset=utf-8'
                self.send_response(200)
            except Exception as e:  # show the failure in the browser instead of a dead tab
                body, ctype = f'scan failed: {e}'.encode(), 'text/plain'
                self.send_response(500)
            self.send_header('Content-Type', ctype)
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    url = f'http://127.0.0.1:{args.port}'
    print(f'Expo dashboard of {args.ref if not args.worktree else "the working tree"} at {url} (Ctrl+C to stop)')
    if not args.no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
