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
  'docs/architecture/ui-modernization.md', 'scripts/ui_design.mjs', 'docs/ui/design-index.json',
  'docs/architecture/ui-design-components.md', 'docs/architecture/ui-design-layouts.md',
]);
const foundations = new Set([
  'frontend/ui/controls.css', 'frontend/ui/cardTypography', 'frontend/ui/textRoles', 'frontend/ui/sectionSpacing',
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
// never qualify anyone by accident. Agents acting with maintainer
// credentials look identical to GitHub, so nothing here distinguishes them;
// agents must never mark a draft ready or approve without explicit
// maintainer authorization (see the design authority docs).
export function designAccepted({ reviews, permissions = {}, author, head, owner }) {
  const perms = new Map(Object.entries(permissions).map(([login, level]) => [login.toLowerCase(), level]));
  const maintainer = login => !!login &&
    (login.toLowerCase() === owner.toLowerCase() || ['admin', 'write'].includes(perms.get(login.toLowerCase())));
  // Maintainer-authored work needs no further ceremony: marking the PR
  // ready for review is the maintainer's explicit acceptance, and this
  // check has already reported the protected scopes for that decision.
  if (maintainer(author)) return { accepted: true, via: 'maintainer-authored PR' };
  const latest = new Map();
  for (const review of reviews) {
    if (!['APPROVED', 'CHANGES_REQUESTED', 'DISMISSED'].includes(review.state)) continue;
    const login = review.user?.login?.toLowerCase();
    if (review.user?.type !== 'User' || !login || login === author.toLowerCase() || !maintainer(login)) continue;
    latest.set(login, review);
  }
  // A maintainer asking for changes on their latest review blocks acceptance
  // until they review the new revision.
  if ([...latest.values()].some(r => r.state === 'CHANGES_REQUESTED')) return { accepted: false, via: null };
  if ([...latest.values()].some(r => r.state === 'APPROVED' && r.commit_id === head)) {
    return { accepted: true, via: 'maintainer approval' };
  }
  return { accepted: false, via: null };
}

// Design contracts are read as data. This file runs from a lone copy of the
// target branch in CI, so the parser lives here and imports nothing local.
const designIndex = 'docs/ui/design-index.json';
const CONTRACT = String.raw`[FCLSA]-[A-Z]+(?:-[A-Z]+)*(?:\.\d+)?`;

// Mask fenced examples for both heading and card parsing.
function markdownLines(text) {
  let fence = null;
  return text.split(/\r?\n/).map(line => {
    const marker = line.match(/^ {0,3}(`{3,}|~{3,})(.*)$/);
    if (fence) {
      if (marker && marker[1][0] === fence[0] && marker[1].length >= fence.length && !marker[2].trim()) fence = null;
      return '';
    }
    if (marker) { fence = marker[1]; return ''; }
    return line;
  });
}

// Rule text is the durable ledger key. Join Markdown continuation lines without
// including nested lists or prose.
function cardFields(lines, keys = null, stopAtProse = false) {
  const fields = {};
  let active = null;
  for (const line of lines) {
    const field = line.match(/^- (\w+):\s*(.*)$/);
    if (field && (!keys || keys.includes(field[1]))) {
      (fields[field[1]] ||= []).push(field[2].trim());
      active = fields[field[1]];
    } else if (active && /^ {2,}\S/.test(line) && !/^\s*[-*+]\s/.test(line)) {
      active[active.length - 1] += ' ' + line.trim();
    } else {
      if (stopAtProse && line.trim()) break;
      active = null;
    }
  }
  return fields;
}

export function parseContracts(text, doc) {
  const lines = text.split(/\r?\n/);
  const visible = markdownLines(text);
  const marks = [];
  visible.forEach((line, at) => {
    const heading = line.match(/^(#{1,4}) (.*)$/);
    const named = heading
      ? heading[2].match(new RegExp(`^(${CONTRACT})(?![\\w.-])\\s*(?:—\\s*)?(.*)$`))
      : line.match(new RegExp(`^\\*\\*(${CONTRACT}\\.\\d+)\\s+([^*]*)`));
    if (heading || named) marks.push({ at, level: heading ? heading[1].length : 9, id: named?.[1], title: named?.[2] });
  });
  const contracts = new Map();
  marks.forEach((mark, i) => {
    if (!mark.id) return;
    if (contracts.has(mark.id)) throw new Error(`${doc}: ${mark.id} is defined twice`);
    const next = marks.slice(i + 1).find(other => other.level <= mark.level || (mark.level === 9));
    // Trim trailing blank lines and rules by line: a regex here backtracks badly.
    let end = next?.at ?? lines.length;
    while (end > mark.at + 1 && ['', '---'].includes(lines[end - 1].trim())) end -= 1;
    const body = lines.slice(mark.at, end).join('\n');
    const section = visible.slice(mark.at + 1, end);
    const cardAt = section.findIndex(line => /^#### Card$/.test(line));
    const card = cardAt < 0 ? {} : cardFields(section.slice(cardAt + 1), null, true);
    // A contract can have additional rule blocks after its first card. Keep
    // them under the H2 owner even when numbered H3 headings intervene.
    let proposed = /\(proposed\b/i.test(lines[mark.at]);
    if (mark.level === 2) {
      const rules = cardFields(section, ['Must', 'Default']);
      for (const key of ['Must', 'Default']) {
        if (rules[key]?.length) card[key] = rules[key];
      }
      proposed ||= section.slice(0, cardAt < 0 ? section.length : cardAt)
        .some(line => /^>\s*Status:\s*proposed\b/i.test(line));
    }
    contracts.set(mark.id, { id: mark.id, title: mark.title.replace(/[.\s]+$/, ''), doc, card, body, proposed });
  });
  return contracts;
}

export function loadDesign(source) {
  const index = JSON.parse(source(designIndex));
  const contracts = new Map();
  for (const doc of index.docs) {
    for (const [id, contract] of parseContracts(source(doc), doc)) {
      if (contracts.has(id)) throw new Error(`${doc}: ${id} is also defined in ${contracts.get(id).doc}`);
      contracts.set(id, contract);
    }
  }
  return { index, contracts };
}

const userInterface = file => !/\.test\./.test(file) &&
  /^(frontend\/.*\.(?:[mc]?[jt]sx?|css)|expo\/(?:app\/.*|App)\.[jt]sx?|src\/templates\/.*\.html|src\/static\/css\/input\.css)$/.test(file);

// Only what the changed files reach. Guidance for a person, never a failure.
export function designScope({ index }, patterns, webAdapters, files) {
  const touched = files.filter(userInterface);
  const stems = new Set(touched.map(stem));
  const reaches = paths => paths.some(path => stems.has(stem(path)));
  const why = new Map();
  const add = (ids, reason) => ids.forEach(id => why.set(id, [...new Set([...(why.get(id) || []), reason])]));
  for (const [id, pattern] of Object.entries(patterns)) {
    if (reaches(Object.keys(pattern.owners))) add(index.families[id]?.contracts || [], 'family ' + id);
  }
  for (const [id, record] of Object.entries(index.records)) {
    if (reaches(Object.keys(record.owners))) add(record.contracts, id);
  }
  for (const [id, layout] of Object.entries(index.layouts)) {
    if (reaches(layout.files)) add([layout.archetype], 'layout ' + id);
  }
  const web = touched.filter(f => /\.web\.[jt]sx?$|^src\/|\.css$/.test(f) || Object.hasOwn(webAdapters, f));
  const platforms = [];
  if (touched.some(f => /\.ios\.[jt]sx?$/.test(f))) platforms.push('iOS file changed: an iOS idiom ships with its Android counterpart in the same change (F-PLAT.3).');
  if (touched.some(f => /\.android\.[jt]sx?$/.test(f))) platforms.push('Android file changed: check the Android column of F-PLAT.4 on an emulator or device.');
  if (touched.some(f => /\.native\.[jt]sx?$/.test(f))) platforms.push('Native file changed: it reaches iOS and Android, so it must be neutral or branch for each (F-PLAT.3).');
  if (web.length) platforms.push('Web presentation changed: check pointer, keyboard, links and width against F-PLAT.7.');
  return { touched, why, platforms };
}

export function designReview(design, patterns, webAdapters, files) {
  const { touched, why, platforms } = designScope(design, patterns, webAdapters, files);
  if (!touched.length) return [];
  const lines = ['', 'Design contracts for the changed files (review guidance, not a static check):'];
  for (const [id, reasons] of why) {
    const contract = design.contracts.get(id);
    if (!contract) continue;
    lines.push(`${id} ${contract.title} · ${reasons.join(', ')} · npm run ui:find -- ${id}`);
    for (const value of contract.card.Must || []) lines.push('  Accept: ' + value);
    for (const value of contract.card.Review || []) lines.push('  Look for: ' + value);
  }
  if (!why.size) lines.push('No contract is mapped to these files. Find the relevant one with npm run ui:find or npm run ui:plan -- --compose.');
  lines.push(...platforms, design.index.platform_reminder);
  lines.push('Judge each change against its own states and platforms; do not audit untouched screens.');
  if (why.size) lines.push('PR body: Design contracts: ' + [...why.keys()].join(', '));
  return lines;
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
  // Guidance never decides acceptance, so a missing or broken index only warns.
  const guidance = () => {
    try {
      const lines = designReview(loadDesign(after), current.patterns || {}, current.web_adapters || {}, files);
      if (lines.length) console.log(lines.join('\n'));
    } catch (error) {
      console.log('Design contracts could not be read: ' + error.message);
    }
  };
  if (!scopes.length) {
    console.log('Routine change. Check family fit, interaction states and visual comparisons.');
    guidance();
    return;
  }
  console.log('Independent design review required for ' + scopes.join(', '));
  for (const id of scopes) {
    const pattern = current.patterns[id];
    if (pattern) console.log(id, '→', pattern.example, '· npm run --silent ui:inventory -- --family', id, '--json');
  }
  console.log('Show the gap, alternatives, affected consumers, before/after evidence and fallback. See docs/architecture/ui-modernization.md.');
  guidance();
  if (!ci) return;
  const json = (path, fallback) => {
    try { return JSON.parse(read(path)); } catch { return fallback; }
  };
  const result = designAccepted({
    reviews: json(process.env.UI_REVIEWS_PATH, []).flat(),
    permissions: json(process.env.UI_MAINTAINERS_PATH, {}),
    author: pr.user.login,
    head,
    owner: pr.base.repo.owner.login,
  });
  if (!result.accepted) {
    console.error('Pending maintainer approval for this exact commit. A maintainer (repository owner, or a user with write or admin permission) can submit an approving review of this revision; a new head needs a fresh approval, and this check re-runs on review events.');
    process.exitCode = 1;
  } else {
    console.log('Design acceptance via ' + result.via + ' for ' + head + '.');
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) run();
