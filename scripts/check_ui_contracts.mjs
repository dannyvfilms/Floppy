// Which UI contracts have an automatic check, and the checks that live here.
//
// A Must or Default line is checked when it says "Checked by `npm run <script>`".
// Usage: npm run check:ui-contracts [-- --list]
import { parse } from '@babel/parser';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

export const DOCS = ['docs/architecture/ui-design-components.md', 'docs/architecture/ui-design-layouts.md'];
const CHECKED = /Checked by `npm run ([\w:-]+)/;

export function contractRules(markdown, scripts) {
  const rules = [];
  let contract = null;
  for (const line of markdown.split('\n')) {
    if (line.startsWith('## ')) contract = line.match(/^## ([A-Z]-[A-Z-]+) /)?.[1] ?? null;
    const rule = contract && line.match(/^- (Must|Default): (.*)/);
    if (!rule) continue;
    const script = rule[2].match(CHECKED)?.[1];
    if (script && !scripts[script]) throw new Error(`${contract} names a check that does not exist: npm run ${script}`);
    rules.push({ contract, level: rule[1], text: rule[2], checked: Boolean(script) });
  }
  return rules;
}

const ROW = /Row$/;
const nameOf = node => node.openingElement?.name?.name;
const hasLogo = node => node.openingElement.attributes.some(attribute => attribute.name?.name === 'image');

// The rows a group draws, through conditions, maps and fragments, not into other rows or groups.
function rowsIn(node, found = []) {
  if (Array.isArray(node)) for (const child of node) rowsIn(child, found);
  else if (node && typeof node === 'object') {
    if (node.type === 'JSXElement' && (ROW.test(nameOf(node) || '') || nameOf(node) === 'RowGroup')) {
      if (ROW.test(nameOf(node))) found.push(node);
      return found;
    }
    // "rows, or else an empty-state row": the two are never drawn together.
    if (node.type === 'ConditionalExpression' && rowsIn(node.consequent).length) return rowsIn(node.consequent, found);
    for (const [key, value] of Object.entries(node)) if (key !== 'openingElement') rowsIn(value, found);
  }
  return found;
}

// C-ROW: if one row in a group has a logo, every row in it has one, opened rows included.
export function missingLogos(source, file) {
  const problems = [];
  const visit = node => {
    if (Array.isArray(node)) return node.forEach(visit);
    if (!node || typeof node !== 'object') return;
    if (node.type === 'JSXElement' && ['RowGroup', 'ExpandableRow'].includes(nameOf(node))) {
      const rows = [...(nameOf(node) === 'ExpandableRow' ? [node] : []), ...rowsIn(node.children)];
      // A spread may carry the logo, so such a group cannot be judged.
      const unknown = rows.some(row => row.openingElement.attributes.some(a => a.type === 'JSXSpreadAttribute'));
      if (!unknown && rows.some(hasLogo)) {
        for (const row of rows.filter(row => !hasLogo(row))) {
          problems.push(`${file}:${row.loc.start.line} <${nameOf(row)}> has no logo beside rows that do (C-ROW)`);
        }
      }
    }
    Object.values(node).forEach(visit);
  };
  visit(parse(source, { sourceType: 'module', plugins: ['jsx'] }));
  return [...new Set(problems)];
}

const sources = directory => readdirSync(directory, { withFileTypes: true }).flatMap(entry => {
  const path = join(directory, entry.name);
  if (entry.isDirectory()) return entry.name === 'node_modules' ? [] : sources(path);
  return /\.jsx$/.test(path) ? [path] : [];
});

function main() {
  const { scripts } = JSON.parse(readFileSync('package.json', 'utf8'));
  const rules = DOCS.flatMap(doc => contractRules(readFileSync(doc, 'utf8'), scripts));
  const open = rules.filter(rule => !rule.checked);
  const contracts = [...new Set(rules.map(rule => rule.contract))];
  const none = contracts.filter(id => rules.every(rule => rule.contract !== id || !rule.checked));
  console.log(`Rules without an automatic check: ${open.length} of ${rules.length}`);
  console.log(`Contracts with no checked rule: ${none.length} of ${contracts.length}`);
  if (process.argv.includes('--list')) for (const rule of open) console.log(`  ${rule.contract} ${rule.level}: ${rule.text}`);
  const problems = ['frontend', 'expo/app'].flatMap(sources).flatMap(file => missingLogos(readFileSync(file, 'utf8'), file));
  // Reported, not failing: the screens found here are not fixed yet.
  console.log(`Rows that break the logo rule: ${problems.length}`);
  for (const problem of problems) console.log(`  ${problem}`);
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? '').href) main();
