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
  '.github/workflows/lint.yml', '.github/workflows/design-acceptance.yml',
  '.github/workflows/owner-auto-merge.yml', 'docs/architecture/ui-modernization.md',
]);
export const DESIGN_LABEL = 'design-accepted';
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

// A maintainer is whoever GitHub reports write or admin permission for;
// the owner always qualifies. Permission lookups that fail stay unknown and
// never qualify anyone by accident. This records a maintainer's deliberate
// action; agents acting with maintainer credentials look identical to
// GitHub, so nothing here distinguishes them (see the design authority docs).
export function designAccepted({ reviews, permissions = {}, labelEvents = [], labels = [],
  author, head, headCommittedAt = '', owner }) {
  const perms = new Map(Object.entries(permissions).map(([login, level]) => [login.toLowerCase(), level]));
  const maintainer = login => !!login &&
    (login.toLowerCase() === owner.toLowerCase() || ['admin', 'write'].includes(perms.get(login.toLowerCase())));
  const latest = new Map();
  for (const review of reviews) {
    if (!['APPROVED', 'CHANGES_REQUESTED', 'DISMISSED'].includes(review.state)) continue;
    const login = review.user?.login?.toLowerCase();
    if (review.user?.type !== 'User' || !login || login === author.toLowerCase() || !maintainer(login)) continue;
    latest.set(login, review);
  }
  // A maintainer asking for changes on their latest review blocks acceptance
  // until they review the new revision, however acceptance is offered.
  if ([...latest.values()].some(r => r.state === 'CHANGES_REQUESTED')) return { accepted: false, via: null };
  if ([...latest.values()].some(r => r.state === 'APPROVED' && r.commit_id === head)) {
    return { accepted: true, via: 'maintainer approval' };
  }
  // Sole-maintainer path: GitHub will not let an author approve their own
  // PR, so a maintainer may accept their own revision with the label. The
  // workflow removes it on every new push, and the label event must also be
  // newer than the head commit, so acceptance cannot survive a new revision
  // even if a removal is missed.
  if (!labels.includes(DESIGN_LABEL)) return { accepted: false, via: null };
  const relevant = labelEvents
    .filter(e => e.label?.name === DESIGN_LABEL && ['labeled', 'unlabeled'].includes(e.event))
    .sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at));
  const last = relevant[relevant.length - 1];
  if (!last || last.event !== 'labeled' || !maintainer(last.actor?.login)) return { accepted: false, via: null };
  if (headCommittedAt && last.created_at && Date.parse(last.created_at) < Date.parse(headCommittedAt)) {
    return { accepted: false, via: null };
  }
  return { accepted: true, via: DESIGN_LABEL + ' label' };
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
  const json = (path, fallback) => {
    try { return JSON.parse(read(path)); } catch { return fallback; }
  };
  const result = designAccepted({
    reviews: json(process.env.UI_REVIEWS_PATH, []).flat(),
    permissions: json(process.env.UI_MAINTAINERS_PATH, {}),
    labelEvents: json(process.env.UI_EVENTS_PATH, []).flat(),
    labels: (pr.labels || []).map(label => label.name),
    author: pr.user.login,
    head,
    headCommittedAt: process.env.UI_HEAD_COMMITTED_AT || '',
    owner: pr.base.repo.owner.login,
  });
  if (!result.accepted) {
    console.error('Pending maintainer design acceptance for this exact commit. A maintainer (repository owner, or a user with write or admin permission) can submit an approving review of this revision, or apply the design-accepted label to accept it. The author cannot approve, new commits invalidate both, and this check re-runs on review and label events.');
    process.exitCode = 1;
  } else {
    console.log('Design acceptance recorded via ' + result.via + ' for ' + head + '.');
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) run();
