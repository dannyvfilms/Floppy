// Prints the design contracts beside the interaction families. The contracts
// are defined once, in the documents listed by docs/ui/design-index.json; this
// only selects and formats them.
import { readFileSync } from 'node:fs';
import { loadDesign } from './ui_review.mjs';

const read = path => readFileSync(path, 'utf8');
export const design = () => loadDesign(read);

const ID = /^[fclsa]-[a-z]+(?:-[a-z]+)*(?:\.\d+)?$/i;
const base = id => id.replace(/\.\d+$/, '');
const singular = word => word.length > 3 ? word.replace(/s$/, '') : word;
const card = (contract, keys, indent = '  ') => keys.flatMap(([key, label]) =>
  (contract.card[key] || []).map(value => indent + label + ': ' + value));
const FULL = [['Use','Use'], ['Choose','Choose'], ['Must','Must'], ['Default','Default'], ['Review','Look for']];
const BRIEF = [['Choose','Choose'], ['Must','Must']];

function contractLines(ids, { contracts }, keys) {
  return ids.flatMap(id => {
    const contract = contracts.get(id);
    if (!contract) throw new Error('Unknown design contract ' + id);
    const lines = card(contract, keys);
    return [`  ${id} ${contract.title} · npm run ui:find -- ${id}`, ...lines.map(line => '  ' + line)];
  });
}

// Keep proposed direction visibly apart from what the code does.
function missing(ids, { index }) {
  const wanted = new Set(ids.map(base));
  return index.capabilities.filter(c => c.status === 'proposed' && c.contracts.some(id => wanted.has(id)))
    .map(c => `  Not implemented yet (${c.id}): ${c.note}`);
}

function capabilityList({ index }) {
  const lines = ['Proposed design direction needs these before agents can rely on it:'];
  const ordered = index.capabilities.filter(c => c.status === 'proposed')
    .sort((a, b) => (a.prerequisite || 99) - (b.prerequisite || 99));
  for (const c of ordered) {
    lines.push(`${c.prerequisite ? c.prerequisite + '.' : '·'} ${c.id} (${c.contracts.join(', ')}) — ${c.note}`, '   Minimum: ' + c.minimum);
  }
  lines.push('Implemented:');
  for (const c of index.capabilities.filter(c => c.status === 'implemented')) lines.push(`· ${c.id} — ${c.note}`);
  return lines.join('\n');
}

export function familyDesign(id, loaded, full) {
  const entry = loaded.index.families[id];
  if (!entry) return '';
  return ['  Design:', ...contractLines(entry.contracts, loaded, full ? FULL : BRIEF),
    '  Foundations: ' + entry.foundations.join(', ') + ' (npm run ui:find -- <ID>)',
    ...missing([...entry.contracts, ...entry.foundations], loaded)].join('\n');
}

export function recordText(id, loaded) {
  const record = loaded.index.records[id];
  return [`\n${id} — ${record.use}`,
    ...Object.entries(record.owners).map(([file, names]) => `  ${file} ${names.join(', ')}`),
    '  Presentation record, not a canonical interaction family. An owner listed here is where to look, not an approved design.',
    ...contractLines(record.contracts, loaded, FULL),
    '  Foundations: ' + record.foundations.join(', '),
    ...missing([...record.contracts, ...record.foundations], loaded)].join('\n');
}

export function matchRecords(query, { index }) {
  const exact = [query, singular(query)].find(id => Object.hasOwn(index.records, id));
  if (exact) return { exact, hits: [exact] };
  const words = query.split(/\s+/).filter(Boolean).map(singular);
  const hits = Object.entries(index.records).filter(([id, record]) => {
    const terms = [id, record.use, ...record.terms, ...Object.values(record.owners).flat()].join(' ').toLowerCase();
    return words.length && words.every(word => terms.includes(word));
  }).map(([id]) => id);
  return { hits };
}

// Returns null when the query is not a contract identifier or list request.
export function findContract(query, loaded) {
  if (['capabilities', 'prerequisites', 'proposed'].includes(query)) return { text: capabilityList(loaded) };
  if (!ID.test(query)) return null;
  const id = query.toUpperCase();
  const contract = loaded.contracts.get(id);
  if (!contract) {
    return { error: `No contract ${id}. Known: ` + [...loaded.contracts.keys()].filter(key => !key.includes('.')).join(', ') };
  }
  const users = [
    ...Object.entries(loaded.index.families).filter(([, f]) => f.contracts.includes(base(id))).map(([name]) => name),
    ...Object.entries(loaded.index.records).filter(([, r]) => r.contracts.includes(base(id))).map(([name]) => name),
  ];
  return { text: [contract.body, '', 'Defined in ' + contract.doc,
    ...(users.length ? ['Owners: ' + [...new Set(users)].map(name => 'npm run ui:find -- ' + name).join(' · ')] : []),
    ...missing([id], loaded), loaded.index.platform_reminder].join('\n') };
}

function platformChrome(contract) {
  return contract.body.match(/^\*\*Platform chrome\.?\*\*[\s\S]*?(?=\n\n\*\*|\n#|$(?![\s\S]))/m)?.[0];
}

export function layoutPlan(name, loaded) {
  const layout = loaded.index.layouts[name];
  if (!layout) return null;
  const archetype = loaded.contracts.get(layout.archetype);
  const lines = [`\nLayout ${name} · ${archetype.id} ${archetype.title}`,
    ...card(archetype, [['Goal','Goal'], ['Zones','Zones'], ['Adapt','Responsive']], ''),
    '', 'Composition principles'];
  for (const id of loaded.index.composition) lines.push(...card(loaded.contracts.get(id), [['Choose', id], ['Must', id]]));
  lines.push('', 'Interaction families: ' + layout.families.map(id => 'npm run ui:find -- ' + id).join(' · '),
    'Component contracts', ...contractLines(layout.contracts, loaded, BRIEF),
    'Sections: ' + layout.sections.join(', ') + ' (npm run ui:plan -- --compose <id>)',
    'Existing files to trace (evidence, not approved designs): ' + layout.files.join(', '),
    '', 'Anti-patterns (judgment)', ...card(archetype, [['Review','Look for']]),
    'Acceptance', ...card(archetype, [['Must','Must'], ['Default','Default']]),
    '', platformChrome(archetype) || '', ...missing([archetype.id, ...layout.contracts, ...loaded.index.composition], loaded),
    loaded.index.platform_reminder, `Full zones and variants: npm run ui:find -- ${archetype.id}`,
    `Design contracts: ${[archetype.id, ...layout.contracts].join(', ')}`);
  return lines.join('\n');
}

export function composePlan(query, loaded) {
  const id = query.toUpperCase();
  if (!Object.hasOwn(loaded.index.sections, id)) return null;
  const section = loaded.contracts.get(id);
  const related = loaded.index.sections[id];
  return [section.body, '', 'Component contracts', ...contractLines(related, loaded, BRIEF),
    ...missing(related, loaded), loaded.index.platform_reminder,
    'Plan this section only; the rest of the page is out of scope.',
    `Design contracts: ${[id, ...related].join(', ')}`].join('\n');
}

// What a task plan adds when no layout was asked for.
export function taskDesign(task, families, loaded) {
  const layouts = loaded.index.tasks[task] || [];
  const ids = [...new Set(families.flatMap(id => loaded.index.families[id]?.contracts || []))];
  const lines = [''];
  if (ids.length) lines.push('Design contracts for these families', ...contractLines(ids, loaded, [['Must','Must']]), ...missing(ids, loaded));
  lines.push('Choose the layout separately:');
  for (const name of layouts) {
    const archetype = loaded.contracts.get(loaded.index.layouts[name].archetype);
    lines.push(`  npm run ui:plan -- ${task} --layout ${name} · ${card(archetype, [['Goal','Goal']], '')[0]}`);
  }
  lines.push('One section of an existing page: npm run ui:plan -- --compose <S-id>', loaded.index.platform_reminder);
  return lines.join('\n');
}
