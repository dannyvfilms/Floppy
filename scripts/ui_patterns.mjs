import { dirname, join } from 'node:path';
import { parse, parseExpression } from '@babel/parser';
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const read = path => readFileSync(path, 'utf8');
const syntax = source => parse(source, { sourceType: 'module', plugins: ['jsx', 'typescript'] }).program;
const ignored = new Set(['start', 'end', 'loc', 'extra', 'leadingComments', 'trailingComments', 'innerComments', 'comments']);
const fingerprint = node => createHash('sha256').update(JSON.stringify(node, (k, v) => ignored.has(k) ? undefined : v)).digest('hex');
function walk(node, visit) {
  if (!node?.type) return;
  visit(node);
  for (const [key, value] of Object.entries(node)) {
    if (ignored.has(key)) continue;
    if (Array.isArray(value)) value.forEach(child => walk(child, visit));
    else if (value?.type) walk(value, visit);
  }
}

// JSON.parse silently keeps only the last value for a duplicate key. Check
// the original object syntax, including escape-equivalent paths, first.
export function parseRegistry(text) {
  const registry = JSON.parse(text);
  walk(parseExpression(text), node => {
    if (node.type !== 'ObjectExpression') return;
    const keys = new Set();
    for (const { key } of node.properties) {
      if (keys.has(key.value)) throw new Error(`Duplicate registry key "${key.value}" at line ${key.loc.start.line}. Consolidate ownership and retain verification evidence.`);
      keys.add(key.value);
    }
  });
  return registry;
}

function namedExports(source) {
  return syntax(source).body.filter(n => n.type === 'ExportNamedDeclaration')
    .flatMap(n => [n.declaration?.id?.name, ...n.specifiers.map(s => s.exported.name),
      ...(n.declaration?.declarations || []).map(d => d.id.name)]).filter(Boolean);
}

export function validatePatterns(patterns, previous, source = read) {
  const errors = [];
  const names = new Set();
  for (const [id, old] of Object.entries(previous || {})) {
    const next = patterns?.[id];
    const same = JSON.stringify(old.owners) === JSON.stringify(next?.owners) &&
      JSON.stringify(old.successor) === JSON.stringify(next?.successor);
    const moved = old.successor && !next?.successor && JSON.stringify(old.successor) === JSON.stringify(next?.owners)
      && Object.entries(old.owners).every(([file, names]) => {
        const exported = namedExports(source(file));
        return !names.some(name => exported.includes(name));
      });
    if (!same && !moved) {
      errors.push(`${id}: canonical ownership is frozen. Extend the current implementation. Owner migrations require a reviewed policy change.`);
    }
  }
  for (const [id, p] of Object.entries(patterns || {})) {
    if (p.successor && Object.keys(p.successor).some(path => existsSync(path))) errors.push(`${id}: finish the registered transfer before adding the replacement module`);
    if (!p.owners || !Object.keys(p.owners).length || ['example','use','platforms','avoid'].some(k => !p[k]?.trim())) {
      errors.push(`${id}: missing owner, consumer, states, adaptations or prohibited alternatives`);
      continue;
    }
    if (previous && !previous[id] && !['evaluated','gap','verification'].every(k => p[k]?.trim())) {
      errors.push(`${id}: document evaluated families, gap and verification before adding a control`);
    }
    const used = adoption(syntax(source(p.example)), p.example, patterns);
    for (const [file, components] of Object.entries(p.owners)) {
      const exported = namedExports(source(file));
      for (const component of components) {
        if (!exported.includes(component)) errors.push(`${file}: missing canonical export ${component}`);
        if (names.has(component)) errors.push(`${component}: duplicate canonical control`);
        names.add(component);
      }
    }
    if (!used.some(item => item.id === id && item.kind === 'render')) errors.push(`${id}: ${p.example} must render a catalog example`);
  }
  return errors;
}

// Rules name exact implementation modules. Registering a feature, adding a new
// pattern or choosing a different architecture classification grants no exemption.
const shared = 'frontend/ui/';
const controls = {
  Modal: ['sheet', 'Modal', 'Modal.native', 'Modal.web'],
  SheetHost: ['sheet', 'expo/app/components/AdaptivePresentationSheet'],
  dialog: ['sheet', 'Modal.web'],
  Button: ['action', 'Button', 'Button.native', 'Button.web'],
  button: ['action', 'Button.web', 'IconButton.web'],
  TextInput: ['group', 'TextField', 'CollectionCopies', 'GroupedRows', 'MarkdownNotes', 'NumberPickerRow', 'MediaCardFormControls', 'DropdownMenu'],
  Switch: ['group', 'CollectionCopies', 'GroupedRows'],
  select: ['selection', 'SelectField.web'],
  textarea: ['markdown', 'TextField.web', 'MarkdownNotes.web'],
  input: ['group', 'TextField.web', 'SelectField.web', 'DateTimePicker.web'],
  DatePicker: ['date', 'DateTimePicker', 'TrackDateRow'],
  DateTimePickerAndroid: ['date', 'DateTimePicker', 'TrackDateRow'],
  TrackCalendar: ['date', 'TrackDateRow', 'DateTimePicker'],
};
const implementations = names => names.map(n => (n.includes('/') ? n : shared + n) + '.jsx');
const roleFamily = { radio: 'selection', checkbox: 'selection', menuitem: 'selection', switch: 'group', tab: 'navigation' };
// These catalog-era exports have no live consumers. Keep the page view
// importable while its legacy modal bodies are retired.
const obsolete = { TrackingModal: 'tracking', DateEntryModal: 'date', NotesModal: 'markdown', SheetModal: 'sheet' };
const raw = new Set(['Pressable', 'TouchableOpacity', 'TouchableHighlight', 'TouchableWithoutFeedback']);
const tones = new Set(['primary','surface','danger-solid','danger-deep','ghost-danger']);

const moduleId = file => file.replace(/\.[mc]?[jt]sx?$/, '').replace(/\.(web|ios|android|native)$/, '');

// Only a named implementation at its catalog path counts. A matching identifier,
// side-effect import or JSX passed off as a comment is not a consumer.
export function adoption(program, file, patterns, compare = false) {
  const owners = new Map();
  for (const [id, pattern] of Object.entries(patterns)) {
    for (const [path, names] of Object.entries(pattern.owners)) {
      for (const name of names) owners.set(moduleId(path) + ':' + name, id);
    }
  }
  const imports = new Map();
  const namespaces = new Map();
  const factories = new Set();
  const evidence = [];
  function record(path, name, node, kind) {
    const id = owners.get(path + ':' + name);
    if (id) evidence.push({ id, name, kind, line: node.loc.start.line, ...(compare && { key: id + name + fingerprint(node) }) });
  }
  for (const n of program.body) {
    if (n.type === 'ImportDeclaration' && n.source.value === 'react') {
      for (const spec of n.specifiers) {
        if (!spec.imported || spec.imported.name === 'createElement') factories.add(spec.local.name);
      }
    }
    if (n.type === 'ImportDeclaration' && n.source.value.startsWith('.') && n.importKind !== 'type') {
      const target = moduleId(join(dirname(file), n.source.value));
      for (const s of n.specifiers) {
        if (s.type === 'ImportNamespaceSpecifier') namespaces.set(s.local.name, target);
        if (s.imported && s.importKind !== 'type') imports.set(s.local.name, [target, s.imported.name]);
      }
    }
    if (n.type === 'ExportNamedDeclaration' && n.declaration) {
      const decl = n.declaration;
      for (const item of decl.declarations || [decl]) {
        const body = item.init || item;
        if (!['ArrowFunctionExpression','FunctionDeclaration','FunctionExpression'].includes(body.type)) continue;
        record(moduleId(file), item.id?.name, item, 'owner');
      }
    }
  }
  // Follow references from exports and mount calls. A disconnected local
  // preview function must not justify a family on a different consumer.
  const locals = new Map();
  const roots = [];
  for (const statement of program.body) {
    if (statement.type === 'FunctionDeclaration') locals.set(statement.id.name, statement);
    else if (statement.type === 'VariableDeclaration') {
      for (const d of statement.declarations) {
        if (d.id.name) locals.set(d.id.name, d);
        if (d.init?.type === 'CallExpression') roots.push(d.init);
      }
    } else if (statement.type !== 'ImportDeclaration') roots.push(statement);
  }
  const reachable = new Set();
  function follow(node) {
    walk(node, ref => {
      if (ref.type !== 'Identifier' && ref.type !== 'JSXIdentifier') return;
      const decl = locals.get(ref.name);
      if (decl && !reachable.has(decl)) {
        reachable.add(decl);
        follow(decl);
      }
    });
  }
  roots.forEach(follow);
  const visited = new Set();
  function visit(n, shadowed = new Set(), rendered = false, bindings = new Map()) {
    if (!n?.type || (n.id?.name && locals.get(n.id.name) === n && !reachable.has(n))) return;
    if (n.type === 'IfStatement' && n.test.type === 'BooleanLiteral') {
      visit(n.test.value ? n.consequent : n.alternate, shadowed, rendered, bindings);
      return;
    }
    if (['ArrowFunctionExpression','FunctionDeclaration','FunctionExpression'].includes(n.type)) {
      shadowed = new Set(shadowed);
      for (const param of n.params) walk(param, child => {
        if (child.type === 'Identifier') shadowed.add(child.name);
      });
      rendered = n.type === 'ArrowFunctionExpression' && n.body.type !== 'BlockStatement';
    }
    if (n.type === 'BlockStatement' || n.type === 'Program') {
      bindings = new Map(bindings);
      shadowed = new Set(shadowed);
      for (const statement of n.body) {
        for (const decl of statement.declarations || [statement]) {
          if (decl.id?.name) {
            shadowed.add(decl.id.name);
            if (decl.init) bindings.set(decl.id.name, decl.init);
          }
        }
      }
    }
    if (rendered && n.type === 'Identifier' && bindings.has(n.name)) {
      const value = bindings.get(n.name);
      if (!visited.has(value)) {
        visited.add(value);
        visit(value, shadowed, true, bindings);
      }
    }
    if (n.type === 'JSXAttribute' && /^on[A-Z]/.test(n.name?.name)) return;
    if (n.type === 'LogicalExpression' && n.left.type === 'BooleanLiteral' &&
        ((n.operator === '&&' && !n.left.value) || (n.operator === '||' && n.left.value))) return;
    if (n.type === 'SequenceExpression') {
      visit(n.expressions.at(-1), shadowed, rendered, bindings);
      return;
    }
    if (n.type === 'ConditionalExpression' && n.test.type === 'BooleanLiteral') {
      visit(n.test.value ? n.consequent : n.alternate, shadowed, rendered, bindings);
      return;
    }
    if (n.type === 'ReturnStatement') rendered = true;
    const factory = n.type === 'CallExpression' && factories.has(n.callee.name || n.callee.object?.name)
      && (!n.callee.object || n.callee.property?.name === 'createElement') && !shadowed.has(n.callee.name || n.callee.object?.name);
    if (rendered && (factory || n.type === 'JSXOpeningElement')) {
      const tag = factory ? n.arguments[0] : n.name;
      const local = tag?.object?.name || tag?.name;
      const binding = tag?.property ? [namespaces.get(local), tag.property.name] : imports.get(local);
      if (binding && !shadowed.has(local)) record(...binding, n, 'render');
    }
    if (n.type === 'BlockStatement') {
      for (const statement of n.body) {
        visit(statement, shadowed, rendered, bindings);
        if (['ReturnStatement','ThrowStatement'].includes(statement.type)) break;
      }
      return;
    }
    for (const [key, value] of Object.entries(n)) {
      if (ignored.has(key)) continue;
      if (Array.isArray(value)) value.forEach(child => visit(child, shadowed, rendered, bindings));
      else if (value?.type) visit(value, shadowed, rendered, bindings);
    }
  }
  visit(program);
  return evidence;
}

export function inspectInteractions(source, file, patterns) {
  const program = syntax(source);
  return {
    uses: adoption(program, file, patterns),
    findings: constructions(source, file, program).map(({id, reason, line}) => ({id, reason, line})),
  };
}

export function constructions(source, file, program = syntax(source)) {
  const findings = [];
  const aliases = new Map();
  const namespaces = new Map();
  const ref = n => {
    if (!n) return {};
    if (n.object) return { name: n.property?.name || n.property?.value, from: namespaces.get(n.object.name) };
    return aliases.get(n.name) || { name: n.name || n.value };
  };
  walk(program, n => {
    if (n.type === 'ImportDeclaration') for (const s of n.specifiers) {
      const from = n.source.value;
      if (s.type === 'ImportNamespaceSpecifier' || s.type === 'ImportDefaultSpecifier') namespaces.set(s.local.name, from);
      aliases.set(s.local.name, { name: s.imported?.name || from.split('/').pop().split('.')[0], from });
    }
    if (n.type === 'ExportNamedDeclaration' && n.source?.value === 'react-native') {
      for (const s of n.specifiers) if (s.local) aliases.set(s.local.name, {name:s.local.name, from:'react-native'});
    }
    if (n.type === 'VariableDeclarator' && n.init) {
      const from = n.init.callee?.name === 'require' ? n.init.arguments[0]?.value : namespaces.get(n.init.name);
      if (n.id.name && from) namespaces.set(n.id.name, from);
      if (n.id.name && (aliases.has(n.init.name) || n.init.object)) aliases.set(n.id.name, ref(n.init));
      if (from) for (const p of n.id.properties || []) if (p.key) aliases.set(p.value.name, { name: p.key.name, from });
    }
  });
  function check(node, target, attrs, children = []) {
    const { name, from } = ref(target);
    const expanded = attrs.flatMap(a => a.type === 'JSXSpreadAttribute' && a.argument.type === 'ObjectExpression'
      ? a.argument.properties : [a]);
    const props = new Map(expanded.map(a => [a.name?.name || a.key?.name, a.value?.expression || a.value || true]));
    const literal = key => props.get(key)?.value;
    const report = (id, reason, allowed = []) => {
      if (!implementations(allowed).includes(file)) findings.push({ id, reason, line: node.loc.start.line, key: id + reason + fingerprint(node) });
    };
    if (name === 'Button' && from !== 'react-native') {
      if (['style','className','danger','flat','secondary','small'].some(k => props.has(k)) ||
          (literal('tone') && !tones.has(literal('tone')) && !(literal('tone') === 'ghost' && props.has('palette'))) ||
          (literal('width') && !['auto','full'].includes(literal('width'))) ||
          (literal('size') && !['sm','base','lg'].includes(literal('size')))) report('action', 'unsupported Button override');
      if (literal('tone') === 'primary' && literal('size') === 'sm') report('action','compact primary action');
    } else if (Object.hasOwn(controls, name)) {
      const [id, ...owners] = controls[name];
      const type = literal('type');
      report(name === 'input' && ['date','time','datetime-local'].includes(type) ? 'date' : id, 'raw ' + name, owners);
    }
    if (raw.has(name)) {
      const role = literal('accessibilityRole') || literal('role');
      if (Object.hasOwn(roleFamily, role)) report(roleFamily[role], 'hand-built ' + role, ['SelectField','DropdownMenu','CollectionCopies','TrackFormTabs']);
      const state = props.get('accessibilityState');
      if (!Object.hasOwn(roleFamily, role) && state?.properties?.some(p => ['checked','selected'].includes(p.key?.name))) report('selection','custom selection state',['SelectField','DropdownMenu','CollectionCopies','TrackFormTabs']);
      const style = props.get('style');
      if (role === 'button' && style) walk(style, n => {
        if (n.key?.name === 'backgroundColor') report('action','locally painted button',['Button','IconButton','DateTimePicker']);
      });
    }
    if (name === 'DateTimePicker' && file.startsWith('expo/app/') && props.has('trackTime')) {
      report('date', 'standalone picker in native tracking editor');
    }
    const buttons = children.filter(c => ref(c.openingElement?.name).name === 'Button');
    if (buttons.length > 1) {
      const attrs = buttons.flatMap(c => c.openingElement.attributes);
      const danger = attrs.some(a => a.name?.name === 'tone' && a.value?.value?.startsWith?.('danger'));
      if (danger || attrs.some(a => ['busy','type'].includes(a.name?.name) || a.value?.value === 'surface')) {
        report(danger ? 'confirmation' : 'action', 'independent submit or confirmation bar',
          ['FormSaveBar','frontend/settings/ConfirmDialog','TrackForm']);
      }
    }
  }
  walk(program, n => {
    if (n.type === 'ExportNamedDeclaration' && n.source?.value === 'react-native') {
      for (const specifier of n.specifiers) check(specifier, specifier.local, []);
    }
    if (['ImportDeclaration','ExportNamedDeclaration','ExportAllDeclaration'].includes(n.type) &&
        /(?:^|\/)MusicView(?:\.jsx)?$/.test(n.source?.value || '')) {
      for (const specifier of n.specifiers || [n]) {
        const original = specifier.imported?.name || specifier.local?.name;
        const wildcard = ['ImportNamespaceSpecifier','ExportAllDeclaration'].includes(specifier.type);
        if (wildcard || Object.hasOwn(obsolete, original)) findings.push({
          id: obsolete[original] || 'tracking', reason: 'obsolete MusicView modal import',
          line: n.loc.start.line, key: fingerprint(specifier),
        });
      }
    }
    if (n.type === 'JSXElement') check(n, n.openingElement.name, n.openingElement.attributes, n.children);
    if (n.type === 'JSXFragment') check(n, null, [], n.children);
    // Identify the composition, even when the feature changes the function name.
    if (['FunctionDeclaration','ArrowFunctionExpression','FunctionExpression'].includes(n.type) &&
        n.params.some(arg => arg.type === 'ObjectPattern' &&
          ['score','notes','status'].every(key => arg.properties.some(p => p.key?.name === key)))) {
      const tags = new Set();
      walk(n.body, child => {
        if (child.type === 'JSXOpeningElement') tags.add(ref(child.name).name);
      });
      if (tags.has('RatingStars') && tags.has('MarkdownNotes') && !tags.has('TrackForm')) {
        findings.push({ id:'tracking', reason:'parallel tracking form', line:n.loc.start.line, key:fingerprint(n) });
      }
    }
    if (n.type === 'CallExpression') {
      const { name } = ref(n.callee);
      if (name === 'createElement') check(n, n.arguments[0], n.arguments[1]?.properties || []);
      if (name === 'confirm' && (!n.callee.object || n.callee.object.name === 'window')) {
        findings.push({ id:'confirmation', reason:'browser confirm', line:n.loc.start.line, key:fingerprint(n) });
      }
    }
  });
  return findings;
}

export function addedConstructions(before, after, file) {
  const remaining = new Map();
  for (const { key } of constructions(before, file)) remaining.set(key, (remaining.get(key) || 0) + 1);
  return constructions(after, file).filter(({ key }) => {
    if (!remaining.get(key)) return true;
    remaining.set(key, remaining.get(key) - 1);
    return false;
  });
}

export function addedTemplateControls(before, after) {
  const [old, current] = JSON.parse(execFileSync('python3', ['scripts/ui_template_controls.py'], {
    input: JSON.stringify([before, after]), encoding: 'utf8',
  }));
  return current.filter(([id, , text]) => {
    const i = old.findIndex(([family, , tag]) => family === id && tag === text);
    if (i < 0) return true;
    old.splice(i, 1);
    return false;
  });
}

export function selectionEvidence(before, after, file, patterns) {
  const old = new Map();
  for (const { key } of adoption(syntax(before), file, patterns, true)) old.set(key, (old.get(key) || 0) + 1);
  const added = new Set();
  for (const { id, key } of adoption(syntax(after), file, patterns, true)) {
    if (old.get(key)) old.set(key, old.get(key) - 1);
    else added.add(id);
  }
  return [...added];
}

export function verifySelection(body, patterns, required = [], observed = null) {
  // Read whole visible lines only. Deleting a hidden span can accidentally
  // join two fragments into a declaration that wasn't present in the PR.
  let fence = '';
  let comment = false;
  body = body.split(/\r?\n/).filter(line => {
    if (fence) {
      const end = line.trim();
      if (end.length >= fence.length && [...end].every(c => c === fence[0])) fence = '';
      return false;
    }
    const marker = !comment && line.match(/^ {0,3}(`{3,}|~{3,})/);
    if (marker) {
      fence = marker[1];
      return false;
    }
    if (!comment && !line.includes('<!--')) return true;
    for (const token of line.match(/<!--|--!?>/g) || []) comment = token === '<!--';
    return false;
  }).join('\n');
  const selected = body.match(/^UI families:[ \t]*(.+)$/im)?.[1]?.trim().split(/[,\s]+/) || [];
  if (!selected.length && observed?.length === 0 && !required.length &&
      /^UI composition:[ \t]*\S[^\r\n]{15,}$/im.test(body)) return [];
  if (!selected.length || !selected.every(id => Object.hasOwn(patterns, id))) {
    return ['Run npm run ui:find and add a line such as "UI families: sheet, tracking" to the PR body. Explain which consumer and API you checked.'];
  }
  if (observed) {
    const unsupported = selected.filter(id => !observed.includes(id));
    if (unsupported.length) return [`No rendered canonical control or owner in the changed files for ${unsupported.join(', ')}. An import alone is insufficient. Run npm run ui:find, then render the selected component.`];
  }
  const missing = [...new Set(required)].filter(id => !selected.includes(id));
  return missing.length ? [`UI families must include the registered decision for ${missing.join(', ')}. Run npm run ui:find to check the consumer.`] : [];
}

// Review a stack without changing branches or treating a branch's older
// checker as the authority. This reviews additions, not the full CI gate.
export function auditRange(base, head, patterns) {
  const git = (...args) => execFileSync('git', args, { encoding: 'utf8', maxBuffer: 8 * 1024 * 1024 });
  const commit = ref => git('rev-parse', '--verify', '--end-of-options', ref + '^{commit}').trim();
  const tip = commit(head);
  const start = git('merge-base', commit(base), tip).trim();
  const changed = git('diff', '--no-renames', '--name-status', '-z', '--diff-filter=AM', start, tip, '--',
    'frontend', 'expo/app', 'expo/App.js', 'src/templates').split('\0');
  const errors = [];
  for (let i = 0; i + 1 < changed.length; i += 2) {
    const file = changed[i + 1];
    const template = file.startsWith('src/templates/') && file.endsWith('.html');
    if (!template && (!/\.[mc]?[jt]sx?$/.test(file) || /\.test\./.test(file))) continue;
    const before = changed[i] === 'A' ? '' : git('show', start + ':' + file);
    const after = git('show', tip + ':' + file);
    const added = template ? addedTemplateControls(before, after).map(([id,line]) =>
      ({id, line, reason:'new server control'})) : addedConstructions(before, after, file);
    for (const issue of added) errors.push(describe(file, issue, patterns));
  }
  return errors;
}

function describe(file, {line, id, reason}, patterns) {
  const names = Object.values(patterns[id].owners).flat().join(', ');
  return `${file}:${line}: ${reason}. Reuse or extend ${names}. Run npm run ui:find -- ${id}`;
}

export function designDecisionErrors(file, decision, patterns, evidence) {
  if (!Array.isArray(decision?.families) || !decision.families.length ||
      !decision.families.every(id => Object.hasOwn(patterns, id)) ||
      !decision.reuse?.trim() || !['composition','extension','new'].includes(decision.kind) ||
      (decision.kind === 'new' && !decision.gap?.trim())) {
    return [`${file}: run npm run ui:find and register design.families, kind, reuse and any new control gap`];
  }
  const errors = [];
  for (const id of decision.families) if (!evidence.includes(id)) {
    errors.push(`${file}: declared ${id} without rendering or implementing its owner. Run npm run ui:find -- ${id}`);
  }
  for (const id of evidence) if (!decision.families.includes(id)) {
    errors.push(`${file}: include the rendered family ${id} in design.families. Run npm run ui:find -- ${id}`);
  }
  return errors;
}

export function checkPatterns(registry, base, paths, readBase) {
  const patterns = registry.patterns;
  if (!patterns) return ['Missing interaction catalog in architecture-registry.json'];
  const errors = validatePatterns(patterns, base?.patterns);
  const changed = new Set(execFileSync('git', ['diff','--name-only','-z',process.env.UI_ARCH_BASE || 'HEAD','--','frontend','expo/app','expo/App.js','src/templates'], { encoding:'utf8' }).split('\0'));
  const untracked = execFileSync('git', ['ls-files','--others','--exclude-standard','-z'], { encoding:'utf8' }).split('\0');
  for (const file of untracked) changed.add(file);
  let presentation = false;
  const observed = [];
  for (const file of paths) {
    if (changed.has(file) && existsSync(file) && /^src\/templates\/.*\.html$/.test(file)) {
      presentation = true;
      for (const [id, line] of addedTemplateControls(readBase?.(file) || '', read(file))) {
        errors.push(`${file}:${line}: new server control. Use a shared React island. Run npm run ui:find -- ${id}`);
      }
    }
    if (!changed.has(file) || !existsSync(file) || !/^(frontend\/|expo\/(app\/|App\.js$))/.test(file) ||
        !/\.[mc]?[jt]sx?$/.test(file) || /\.test\./.test(file)) continue;
    if (/\.[jt]sx$/.test(file) || file === 'expo/App.js') presentation = true;
    const previous = readBase?.(file) || '';
    const evidence = selectionEvidence(previous, read(file), file, patterns);
    observed.push(...evidence);
    if (evidence.length) presentation = true;
    const entry = registry.universal?.[file] || registry.platform?.[file] || registry.web_adapters?.[file];
    if (entry && !previous && file.startsWith('frontend/ui/') &&
        (registry.universal?.[file] || registry.platform?.[file]?.kind === 'presentation' || /\.[jt]sx$/.test(file))) {
      presentation = true;
      errors.push(...designDecisionErrors(file, entry.design, patterns, evidence));
    }
    for (const issue of addedConstructions(previous, read(file), file)) {
      errors.push(describe(file, issue, patterns));
    }
  }
  if (presentation && (process.env.GITHUB_EVENT_NAME === 'pull_request' || process.env.UI_REVIEW_BODY)) {
    const body = process.env.GITHUB_EVENT_NAME === 'pull_request'
      ? JSON.parse(read(process.env.GITHUB_EVENT_PATH)).pull_request.body || '' : read(process.env.UI_REVIEW_BODY);
    errors.push(...verifySelection(body, patterns, observed, observed));
  }
  return errors;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const { patterns } = parseRegistry(read('docs/ui/architecture-registry.json'));
  if (process.argv[2] === '--audit') {
    if (process.argv.length !== 5) throw new Error('Usage: npm run ui:audit -- <base> <head>');
    const issues = auditRange(process.argv[3], process.argv[4], patterns);
    console.log(issues.join('\n') || 'No added competing constructs detected. Check the actual interaction and evidence.');
    process.exit(issues.length ? 1 : 0);
  }
  if (process.argv[2] === '--inventory') {
    const source = JSON.parse(readFileSync(0, 'utf8'));
    const policy = createHash('sha256').update(read('scripts/ui_patterns.mjs')).update(JSON.stringify(patterns))
      .update(read('scripts/ui_template_controls.py')).digest('hex').slice(0, 12);
    // A stack may already contain the approved owner transfer.
    for (const p of Object.values(patterns)) {
      if (p.successor && Object.keys(p.successor).every(path => Object.hasOwn(source, path))) {
        p.owners = p.successor;
      }
    }
    const result = {};
    for (const [file, text] of Object.entries(source)) {
      try { result[file] = inspectInteractions(text, file, patterns); }
      catch (error) { throw new Error(`${file}: ${error.message}`); }
    }
    process.stdout.write(JSON.stringify({ patterns, files: result, policy }));
  } else {
  const query = process.argv.slice(2).join(' ').trim().toLowerCase();
  const hits = Object.hasOwn(patterns, query) ? [[query, patterns[query]]] :
    Object.entries(patterns).filter(([id, p]) => {
      const terms = [id, ...Object.keys(p.owners), ...Object.values(p.owners).flat(),
        p.use, p.platforms, p.avoid, ...(p.search || [])].join(' ').toLowerCase();
      return query.split(/\s+/).every(t => terms.includes(t));
    });
  if (!hits.length) {
    console.error('No match. Inspect these families before proposing a component:', Object.keys(patterns).join(', '));
    process.exitCode = 1;
  }
  for (const [id, p] of hits) {
    console.log(`\n${id} — ${p.use}`);
    for (const [file, names] of Object.entries(p.owners)) console.log(' ', file, names.join(', '));
    console.log('  Example', p.example, '\n ', p.platforms, '\n  Avoid', p.avoid);
    console.log('  Candidates: npm run ui:inventory -- --family', id);
    if (p.gallery) {
      console.log('  Dashboard: python3 scripts/expo_dashboard.py --worktree');
      console.log('  Expo (from expo/): EXPO_PUBLIC_INTERACTION_PREVIEW=' + p.gallery + ' npx expo start');
    }
  }
}
}
