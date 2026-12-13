// Pure Node, no packages. Lint runs the target branch copy before installing
// dependencies. PR files are data, never modules or CLI arguments from prose.
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const registry = 'docs/ui/architecture-registry.json';
const ledger = 'docs/ui/component-register.md';
const git = (...args) => execFileSync('git', args, { encoding: 'utf8', maxBuffer: 16 * 1024 * 1024 });
const read = path => readFileSync(path, 'utf8');
const stem = path => path.replace(/(?:\.(?:ios|android|native|web))?\.[mc]?[jt]sx?$/, '');
const policy = new Set([
  'scripts/ui_patterns.mjs', 'scripts/ui_review.mjs', 'scripts/check_ui_architecture.mjs',
  'scripts/ui_template_controls.py', 'scripts/check_ui_architecture.test.mjs',
  '.github/workflows/lint.yml', 'docs/architecture/ui-modernization.md',
]);
const foundations = new Set([
  'frontend/ui/controls.css', 'frontend/ui/cardTypography', 'frontend/ui/sectionSpacing',
  'frontend/ui/separatorColor', 'frontend/ui/Modal', 'expo/app/components/SheetHost',
  'expo/app/surfaces/NativeShell', 'expo/app/safeAreaSpacing', 'expo/app/theme',
  'expo/app/themeColor', 'expo/app/themeState',
]);

const signoffs = text => text.split(/\r?\n/).filter(line => line.startsWith('- Sign-off:')).sort();
const different = (a, b) => JSON.stringify(a) !== JSON.stringify(b);

export function reviewScope(before, after, files, oldLedger, newLedger) {
  const scopes = new Set();
  const old = before.patterns || {};
  const next = after.patterns || {};
  const changed = new Set(files.map(stem));
  for (const id of new Set([...Object.keys(old), ...Object.keys(next)])) {
    const owners = [...Object.keys(old[id]?.owners || {}), ...Object.keys(next[id]?.owners || {})];
    if (different(old[id], next[id]) || owners.some(path => changed.has(stem(path)))) scopes.add(id);
  }
  for (const path of files) {
    if (policy.has(path)) scopes.add('policy');
    if (foundations.has(stem(path))) scopes.add('foundation');
  }
  if (different(signoffs(oldLedger), signoffs(newLedger))) scopes.add('sign-off');
  for (const section of ['universal', 'platform', 'web_adapters']) {
    for (const [path, entry] of Object.entries(after[section] || {})) {
      const decision = entry.design;
      if (decision && decision.kind !== 'composition' &&
          (changed.has(stem(path)) || different(before[section]?.[path]?.design, decision))) {
        for (const id of decision.families || []) scopes.add(id);
      }
    }
  }
  return [...scopes].sort();
}

// A sign-off on a file or a screenshot does not endorse a composition.
// Bind deliberate references to the catalog, example and platform variants.
export function referenceDigest(id, pattern, paths, source) {
  const roots = new Set([...Object.keys(pattern.owners), pattern.example].map(stem));
  const hash = createHash('sha256').update(JSON.stringify([id, pattern]));
  for (const path of paths.filter(p => roots.has(stem(p))).sort()) {
    hash.update(JSON.stringify([path, source(path)]));
  }
  return hash.digest('hex');
}

export function referenceStatus(id, pattern, paths, source, trustedLedger) {
  const digest = referenceDigest(id, pattern, paths, source);
  const prefix = 'Design reference: ' + id + '@';
  const lines = signoffs(trustedLedger).filter(line => line.includes(prefix));
  const approved = lines.some(line => line.endsWith(prefix + digest + '.') &&
    [pattern.example, ...Object.keys(pattern.owners)].every(path => line.includes('\x60' + path + '\x60')));
  return { digest, status: approved ? 'owner reference' : lines.length ? 'review again' : 'implementation only' };
}

export function referenceReader() {
  // Never read an approval from the feature checkout. Missing history is
  // unverified, including a shallow checkout without the integration ref.
  let trusted = '';
  let catalog = {};
  if (execFileSync('git', ['branch','-r','--list','origin/latest'], { encoding: 'utf8' }).trim()) {
    trusted = git('show', 'origin/latest:' + ledger);
    catalog = JSON.parse(git('show','origin/latest:' + registry)).patterns || {};
  }
  const paths = git('ls-files','-z','--cached','--others','--exclude-standard','--','frontend','expo/app')
    .split('\0').filter(path => path && existsSync(path));
  return (id, pattern) => {
    const result = referenceStatus(id, pattern, paths, read, trusted);
    const base = catalog[id];
    if (!base || different(base.owners, pattern.owners) || base.example !== pattern.example) {
      result.status = 'proposed owner or example · verify against latest';
    }
    return result;
  };
}

export function approvedReview(reviews, { author, head, reviewers, scopes }) {
  const latest = new Map();
  for (const review of reviews) {
    if (!['APPROVED','CHANGES_REQUESTED','DISMISSED'].includes(review.state)) continue;
    const login = review.user?.login?.toLowerCase();
    if (review.user?.type !== 'User' || !login || login === author.toLowerCase() || !reviewers.includes(login)) continue;
    latest.set(login, review);
  }
  if ([...latest.values()].some(r => r.state === 'CHANGES_REQUESTED')) return false;
  return [...latest.values()].some(review => {
    if (review.state !== 'APPROVED' || review.commit_id !== head) return false;
    const first = (review.body || '').trim().split(/\r?\n/)[0];
    const ids = first.match(/^Design accepted: ([a-z0-9_, -]+)$/)?.[1].split(/[, ]+/) || [];
    return !different([...new Set(ids)].sort(), scopes);
  });
}

function run() {
  const ci = process.argv.includes('--ci');
  const pr = ci ? JSON.parse(read(process.env.GITHUB_EVENT_PATH)).pull_request : null;
  if (ci && !pr) throw Error('Design review requires a pull request event');
  const base = git('rev-parse','--verify','--end-of-options',
    (pr?.base.sha || process.argv[2] || process.env.UI_ARCH_BASE || 'HEAD') + '^{commit}').trim();
  const head = pr?.head.sha;
  const start = head ? git('merge-base',base,head).trim() : base;
  const files = git('diff','--no-renames','--name-only','-z',start,...(head ? [head] : []),'--').split('\0').filter(Boolean);
  if (!head) files.push(...git('ls-files','--others','--exclude-standard','-z').split('\0').filter(Boolean));
  const before = path => git('show',start + ':' + path);
  const after = path => head ? git('show',head + ':' + path) : read(path);
  const current = JSON.parse(after(registry));
  const scopes = reviewScope(JSON.parse(before(registry)), current, files, before(ledger), after(ledger));
  if (!scopes.length) {
    console.log('Routine change. Check family fit, interaction states and visual comparisons.');
    return;
  }
  console.log('Independent design review required for ' + scopes.join(', '));
  for (const id of scopes) {
    const pattern = current.patterns[id];
    if (pattern) console.log(id, '→', pattern.example, '· npm run --silent ui:inventory -- --family', id, '--json');
  }
  console.log('Show the gap, alternatives, affected consumers, before/after evidence and fallback. See docs/architecture/ui-modernization.md.');
  if (!ci) return;
  const reviewers = [pr.base.repo.owner.login, ...(process.env.UI_DESIGN_REVIEWERS || '').split(',')]
    .map(name => name.trim().toLowerCase()).filter(Boolean);
  const pages = JSON.parse(read(process.env.UI_REVIEWS_PATH));
  if (!approvedReview(pages.flat(), { author: pr.user.login, head, reviewers, scopes })) {
    console.error('Missing independent design acceptance on this exact commit. A PR body, local sign-off or ordinary code review cannot substitute. Re-run lint after review.');
    process.exitCode = 1;
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) run();
