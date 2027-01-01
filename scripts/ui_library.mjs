// What each shared component's rule is, who uses it, and which screens still
// decide its look. Reads {path: source} on stdin and prints JSON for
// scripts/expo_dashboard.py. Sources are parsed as data and never run.
import { readFileSync } from 'node:fs';
import { posix } from 'node:path';
import { pathToFileURL } from 'node:url';
import { parse } from '@babel/parser';
import { loadDesign } from './ui_review.mjs';

const EXTENSIONS = ['', '.jsx', '.js', '.web.jsx', '.native.jsx', '.ios.jsx', '.android.jsx', '.web.js', '.native.js',
  '.ios.js', '.android.js', '/index.js', '/index.jsx'];
const SHARED = /^(frontend\/(ui|settings)|expo\/app\/components)\//;
const canonical = path => path.replace(/\.(web|native|ios|android)(?=\.jsx?$)/, '');
// Props that hand a component its colours or styling. Choices such as `tone`, `size` and `variant` are the
// component's own vocabulary, so a screen picking one is not an override.
export const LOOK = /^(palette|colors|buttonPalette|style|\w+Style|color|\w+Color|radius|shape)$/;
// Props that are styling on one component only. Elsewhere `appearance` is an ordinary on/off choice.
const OWN_LOOK = { Badge: ['appearance'] };
const SKIP = new Set(['loc', 'start', 'end', 'extra', 'leadingComments', 'trailingComments', 'innerComments']);

export function componentUse(sources, owners = new Set()) {
  const trees = {};
  for (const [path, source] of Object.entries(sources)) {
    try { trees[path] = parse(source, { sourceType: 'module', plugins: ['jsx'] }).program.body; } catch { /* ui:inventory reports unreadable files */ }
  }
  const resolve = (from, spec) => {
    if (!spec?.startsWith('.')) return null;
    const base = posix.join(posix.dirname(from), spec);
    return EXTENSIONS.map(end => base + end).find(path => trees[path]) || null;
  };
  const declares = (node, name) => node.declaration?.id?.name === name
    || node.declaration?.declarations?.some(item => item.id.name === name);
  // Follow re-exports to the file that defines the component.
  const origin = (path, name, seen = new Set()) => {
    const key = path + '#' + name;
    if (!path || seen.has(key)) return null;
    seen.add(key);
    for (const node of trees[path] || []) {
      if (name === 'default' && node.type === 'ExportDefaultDeclaration') {
        const symbol = node.declaration.id?.name || node.declaration.name || posix.basename(canonical(path)).split('.')[0];
        return [path, symbol];
      }
      if (node.type === 'ExportNamedDeclaration') {
        if (declares(node, name)) return [path, name];
        const item = node.specifiers.find(specifier => specifier.exported?.name === name);
        if (item && node.source) return origin(resolve(path, node.source.value), item.local.name, seen);
        if (item) {
          for (const entry of trees[path]) if (entry.type === 'ImportDeclaration') {
            const imported = entry.specifiers.find(specifier => specifier.local.name === item.local.name);
            if (imported) return origin(resolve(path, entry.source.value), imported.imported?.name || 'default', seen);
          }
          return [path, item.local.name];
        }
      } else if (node.type === 'ExportAllDeclaration') {
        const found = origin(resolve(path, node.source.value), name, seen);
        if (found) return found;
      }
    }
    return null;
  };

  const uses = [];
  for (const [path, body] of Object.entries(trees)) {
    const imported = new Map();
    for (const node of body) if (node.type === 'ImportDeclaration') {
      for (const item of node.specifiers) {
        if (item.type === 'ImportNamespaceSpecifier') continue;
        const found = origin(resolve(path, node.source.value), item.imported?.name || 'default');
        if (found && (SHARED.test(found[0]) || owners.has(found[0]))) imported.set(item.local.name, [canonical(found[0]), found[1]]);
      }
    }
    if (!imported.size) continue;
    (function walk(node) {
      if (Array.isArray(node)) { node.forEach(walk); return; }
      if (!node || typeof node !== 'object') return;
      if (node.type === 'JSXOpeningElement' && imported.has(node.name.name)) {
        const [owner, name] = imported.get(node.name.name);
        uses.push({ owner, name, path, line: node.loc.start.line,
          look: node.attributes.map(item => item.name?.name).filter(prop => prop && (LOOK.test(prop) || OWN_LOOK[name]?.includes(prop))) });
      }
      for (const key of Object.keys(node)) if (!SKIP.has(key)) walk(node[key]);
    })(body);
  }
  return uses;
}

function summary(owner, name, uses) {
  const props = {};
  const files = new Map();
  let overridden = 0;
  for (const use of uses) {
    const file = files.get(use.path) || { path: use.path, uses: 0, lines: [] };
    file.uses += 1;
    if (use.look.length) { overridden += 1; file.lines.push(use.line); }
    for (const prop of use.look) props[prop] = (props[prop] || 0) + 1;
    files.set(use.path, file);
  }
  return { name, owner, uses: uses.length, overridden,
    props: Object.entries(props).sort((a, b) => b[1] - a[1]),
    files: [...files.values()].sort((a, b) => b.lines.length - a.lines.length || b.uses - a.uses || a.path.localeCompare(b.path)) };
}

export function library(sources, patterns, design) {
  const grouped = new Map();
  const owners = new Set([...Object.values(patterns), ...Object.values(design.index.records)].flatMap(item => Object.keys(item.owners)));
  for (const use of componentUse(sources, owners)) {
    // The gallery shows the components. It isn't one of their consumers.
    if (use.path === 'frontend/ui/InteractionGallery.jsx') continue;
    const key = use.owner + '#' + use.name;
    grouped.set(key, [...(grouped.get(key) || []), use]);
  }
  const claimed = new Set();
  const once = items => [...new Map(items.map(item => [canonical(item.owner) + item.name, item])).values()];
  const entry = (id, item, contracts, kind) => ({
    id, kind, use: item.use, choose: item.choose, avoid: item.avoid, example: item.example, gallery: item.gallery,
    components: once(Object.entries(item.owners).flatMap(([path, names]) => names.filter(name => /^[A-Z][a-z]/.test(name)).map(name => {
      const key = canonical(path) + '#' + name;
      claimed.add(key);
      return summary(path, name, grouped.get(key) || []);
    }))),
    rules: contracts.map(rule => design.contracts.get(rule)).filter(Boolean).map(rule => ({
      id: rule.id, title: rule.title, doc: rule.doc, must: rule.card.Must || [], default: rule.card.Default || [],
    })),
  });
  const entries = [
    ...Object.entries(patterns).map(([id, item]) => entry(id, item, design.index.families[id]?.contracts || [], 'control')),
    ...Object.entries(design.index.records).map(([id, item]) => entry(id, item, item.contracts, 'presentation')),
  ];
  // Include every observed JSX consumer of an unregistered shared owner.
  const undefinedLook = [...grouped].filter(([key]) => !claimed.has(key))
    .map(([key, uses]) => summary(...key.split('#'), uses))
    .sort((a, b) => b.uses - a.uses || a.name.localeCompare(b.name) || a.owner.localeCompare(b.owner));
  return { entries, unruled: undefinedLook };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const sources = JSON.parse(readFileSync(0, 'utf8'));
  const { patterns } = JSON.parse(readFileSync('docs/ui/architecture-registry.json', 'utf8'));
  process.stdout.write(JSON.stringify(library(sources, patterns, loadDesign(path => readFileSync(path, 'utf8')))));
}
