import { headingFindings } from './ui_heading_checks.mjs';
import { rowFindings } from './ui_row_checks.mjs';
import { typeFindings } from './ui_type_checks.mjs';
import { colorFindings } from './ui_color_checks.mjs';
import { navigationFindings } from './ui_navigation_checks.mjs';
import { choiceAdvisories, choiceFindings } from './ui_choice_checks.mjs';
import { surfaceAdvisories, surfaceFindings } from './ui_surface_checks.mjs';
import { toolbarAdvisories, toolbarFindings } from './ui_toolbar_checks.mjs';
import { referenceReader } from './ui_review.mjs';
import { composePlan, design, familyDesign, findContract, layoutPlan, matchRecords, recordText, taskDesign } from './ui_design.mjs';
import { dirname, join } from 'node:path';
import { parse, parseExpression } from '@babel/parser';
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const read = path => readFileSync(path, 'utf8');
const syntax = source => parse(source, { sourceType: 'module', plugins: ['jsx', 'typescript'] }).program;
const ignored = new Set(['start', 'end', 'loc', 'extra', 'leadingComments', 'trailingComments', 'innerComments', 'comments']);
// Toolbar checks use selection as their catalog family.
const toolbarIssues = issues => issues.map(issue => ({ ...issue, id: 'selection' }));
// The shared Button owns its colours and height (C-ACTION.2). Taking a palette off a button, or naming its size or tone,
// doesn't make it, or the dialog around it, a new control. A bar that gains a red button is still reported by name.
const buttonLooks = new Set(['palette', 'buttonPalette', 'size', 'tone']);
const isButton = holder => holder.type === 'JSXOpeningElement' && /Button$/.test(holder.name?.name || '');
export const fingerprint = node => createHash('sha256').update(JSON.stringify(node, function (k, v) {
  if (ignored.has(k)) return undefined;
  if (k !== 'attributes' || !Array.isArray(v)) return v;
  return v.filter(a => !(isButton(this) ? buttonLooks.has(a.name?.name) : a.name?.name === 'buttonPalette'));
})).digest('hex');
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
    if (!/^[a-z][a-z0-9-]*$/.test(id) || ['policy','sign-off','foundation'].includes(id)) {
      errors.push(`${id}: use a distinct lower-case family ID`);
    }
    if (p.successor && Object.keys(p.successor).some(path => existsSync(path))) errors.push(`${id}: finish the registered transfer before adding the replacement module`);
    if (!p.owners || !Object.keys(p.owners).length || ['example','use','platforms','avoid','choose','check'].some(k => typeof p[k] !== 'string' || !p[k].trim())) {
      errors.push(`${id}: missing owner, consumer, decision (choose), acceptance exercise (check), states, adaptations or prohibited alternatives`);
      continue;
    }
    if (previous && !Object.hasOwn(previous,id) && (!['evaluated','gap','verification'].every(k =>
        typeof p[k] === 'string' && p[k].trim().split(/\s+/).length >= 4) ||
        !Object.keys(previous).some(key => p.evaluated.split(/[^a-z0-9_-]+/i).includes(key)) ||
        Object.hasOwn(p.owners, p.example))) {
      errors.push(`${id}: document evaluated families by ID, the missing capability, verification and a separate mounted example before adding a control`);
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
const webAdapters = new Set(Object.keys(JSON.parse(read('docs/ui/architecture-registry.json')).web_adapters || {}));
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
const tones = new Set(['primary','surface','danger-solid','danger-deep','ghost-danger','ghost','text','text-quiet']);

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

// Raw primitives that `constructions` does not already flag (it owns Modal,
// TextInput, Switch and DOM controls) but that usually hand-roll a canonical
// family. These are heuristics, not violations: a primitive may be a legitimate platform
// implementation, so they are reported apart from deterministic findings.
const RAW_PRIMITIVES = {
  Pressable: 'action', TouchableOpacity: 'action', TouchableHighlight: 'action', TouchableWithoutFeedback: 'action',
  ActionSheetIOS: 'selection', Picker: 'selection', DateTimePicker: 'date', RNDateTimePicker: 'date',
};
const RAW_PACKAGES = /^react-native($|-picker|-modal|-date|-datepicker|-community\/datetimepicker|\/)|^@react-native-/;

export function candidates(program, file, patterns) {
  const owned = new Set(Object.values(patterns).flatMap(p => [...Object.keys(p.owners), ...Object.keys(p.successor || {})]));
  const reviewed = [
    ...choiceAdvisories(program, file, fingerprint),
    ...surfaceAdvisories(program, file, fingerprint),
    ...toolbarIssues(toolbarAdvisories(program, file, fingerprint)),
  ].map(({ id, reason, line }) => ({ id, reason, line }));
  if (owned.has(file)) return reviewed;
  const raw = new Map();
  for (const n of program.body) {
    if (n.type !== 'ImportDeclaration' || !RAW_PACKAGES.test(n.source.value)) continue;
    for (const s of n.specifiers) {
      const name = s.imported?.name || (s.type === 'ImportDefaultSpecifier' ? s.local.name : null);
      if (name && Object.hasOwn(RAW_PRIMITIVES, name)) raw.set(s.local.name, name);
    }
  }
  const found = [];
  walk(program, n => {
    if (n.type === 'JSXOpeningElement' && raw.has(n.name.name)) {
      const name = raw.get(n.name.name);
      found.push({ id: RAW_PRIMITIVES[name], reason: 'bare ' + name, line: n.loc.start.line });
    }
    if (n.type === 'CallExpression' && n.callee.object?.name === 'Alert' && n.callee.property?.name === 'alert') {
      found.push({ id: 'confirmation', reason: 'bare Alert.alert', line: n.loc.start.line });
    }
  });
  return [...found, ...reviewed];
}

export function inspectInteractions(source, file, patterns) {
  const program = syntax(source);
  return {
    uses: adoption(program, file, patterns),
    findings: constructions(source, file, program).map(({id, reason, line}) => ({id, reason, line})),
    candidates: candidates(program, file, patterns),
  };
}

export function constructions(source, file, program = syntax(source)) {
  const findings = [];
  const aliases = new Map();
  const namespaces = new Map();
  const values = new Map();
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
      if (n.id.name) values.set(n.id.name, n.init);
      const from = n.init.callee?.name === 'require' ? n.init.arguments[0]?.value : namespaces.get(n.init.name);
      if (n.id.name && from) namespaces.set(n.id.name, from);
      if (n.id.name && (aliases.has(n.init.name) || n.init.object ||
          (/^[A-Z]/.test(n.id.name) && /^[A-Z]/.test(n.init.name || '')))) aliases.set(n.id.name, ref(n.init));
      if (from) for (const p of n.id.properties || []) if (p.key) aliases.set(p.value.name, { name: p.key.name, from });
    }
  });
  // Resolve local style declarations, including StyleSheet.create and aliases.
  // Expressions involving measurements remain expressions and are never
  // treated as fixed offsets.
  function resolveValue(n, seen = new Set()) {
    if (!n || seen.has(n)) return n;
    seen.add(n);
    if (n.type === 'Identifier' && values.has(n.name)) return resolveValue(values.get(n.name), seen);
    if (n.type === 'CallExpression' && ref(n.callee.object).name === 'StyleSheet' &&
        n.callee.property?.name === 'create') return resolveValue(n.arguments[0], seen);
    if (n.type === 'MemberExpression') {
      const object = resolveValue(n.object, seen);
      const key = n.property?.name || n.property?.value;
      const property = object?.properties?.find(p => (p.key?.name || p.key?.value) === key);
      if (property) return resolveValue(property.value, seen);
    }
    return n;
  }
  function styleProperties(style) {
    const resolved = resolveValue(style);
    if (resolved?.type === 'ArrayExpression') return new Map(resolved.elements.flatMap(s => [...styleProperties(s)]));
    if (resolved?.type !== 'ObjectExpression') return new Map();
    return new Map(resolved.properties.filter(p => p.key).map(p => [p.key.name || p.key.value, p]));
  }
  function styleNameOf(style, seen = new Set()) {
    if (!style || seen.has(style)) return '';
    seen.add(style);
    if (style.type === 'Identifier' && values.has(style.name)) return styleNameOf(values.get(style.name), seen);
    return style.property?.name || '';
  }
  function fixedMenuOffsets(properties, backdrop) {
    return [...properties].filter(([key, p]) => {
      const value = resolveValue(p.value);
      return (key === 'top' || (backdrop && ['paddingTop','marginTop'].includes(key))) &&
        ((value?.type === 'NumericLiteral' && value.value !== 0) ||
        (value?.type === 'StringLiteral' && /^-?\d+(?:\.\d+)?(?:px|dp|%)?$/.test(value.value) && parseFloat(value.value) !== 0));
    }).map(([, p]) => p);
  }
  function propsOf(attrs) {
    const expanded = attrs.flatMap(a => a.type === 'JSXSpreadAttribute' && a.argument.type === 'ObjectExpression'
      ? a.argument.properties : [a]);
    return new Map(expanded.map(a => [a.name?.name || a.key?.name || a.key?.value, a.value?.expression || a.value || true]));
  }
  function check(node, target, attrs, children = []) {
    const { name, from } = ref(target);
    const props = propsOf(attrs);
    const literal = key => props.get(key)?.value;
    const report = (id, reason, allowed = []) => {
      if (!implementations(allowed).includes(file)) findings.push({ id, reason, line: node.loc.start.line, key: id + reason + fingerprint(node) });
    };
    const direct = children.filter(child => child.type === 'JSXElement').map(child => child.openingElement);
    const hasChild = (...names) => direct.some(child => names.includes(ref(child.name).name));
    // A menu rendered at a screen offset loses its relationship to its
    // trigger when the screen scrolls, rotates or changes size.
    const style = props.get('style');
    const styleName = styleNameOf(style);
    const label = props.get('accessibilityLabel')?.value || '';
    const backdrop = /backdrop|menu overlay/i.test(styleName + ' ' + label);
    const properties = styleProperties(style);
    const offsets = fixedMenuOffsets(properties, backdrop);
    if (offsets.length && node.type === 'JSXElement') {
      const role = props.get('accessibilityRole')?.value || props.get('role')?.value;
      const positioned = ['absolute','fixed'].includes(properties.get('position')?.value?.value);
      const menuSurface = role === 'menu' || /menu|popover|backdrop/i.test(styleName + ' ' + label) || positioned;
      let menu = ['menu','menuitem'].includes(role);
      for (const child of children) walk(child, n => {
        if (n.type !== 'JSXOpeningElement') return;
        const childProps = propsOf(n.attributes);
        if (['menu','menuitem'].includes(childProps.get('accessibilityRole')?.value || childProps.get('role')?.value)) menu = true;
      });
      if (menu && menuSurface) {
        const reason = 'menu uses a fixed screen offset. Anchor it to its trigger with DropdownMenu';
        findings.push({ id: 'selection', reason, line: node.loc.start.line,
          key: 'menu-offset' + offsets.map(fingerprint).join('') });
      }
    }
    if (name === 'RowGroup' && hasChild('RowGroup', 'GroupSurface')) {
      report('group', 'nested group surfaces hide hierarchy. Put rows inside one RowGroup or use sibling sections');
    }
    if (name === 'ScrollView' && hasChild('ScrollView') && !props.has('horizontal') &&
        direct.some(child => ref(child.name).name === 'ScrollView' && !propsOf(child.attributes).has('horizontal'))) {
      report('sheet', 'two directly nested vertical scroll owners. Let the screen or sheet own scrolling');
    }
    if (['SelectField','GroupedSelectRow'].includes(name) && props.has('onValueChange') && !props.has('onChange')) {
      report('selection', 'SelectField emits onChange(event). Read event.target.value or adapt the native picker');
    }
    if (name === 'GroupedSwitchRow' && (props.has('onPress') || props.has('onChange'))) {
      report('group', 'GroupedSwitchRow expects onValueChange(boolean). Use Button for a command');
    }
    if (name === 'GroupedRow' && props.has('onPress') && hasChild('Button','SelectField','GroupedSwitchRow')) {
      report('group', 'nested press targets. Give the row one action or place the secondary action alongside it');
    }
    if (['RowGroup','GroupedSwitchRow','GroupSurface','GroupHeading'].includes(name) &&
        ((literal('variant') === 'web' && !webAdapters.has(file) && !/\.web\.[jt]sx?$/.test(file)) ||
        (literal('variant') === 'native' && (webAdapters.has(file) || /\.web\.[jt]sx?$/.test(file))))) {
      report('group', 'wrong platform variant. Receive variant from the platform host');
    }
    if (name === 'Button' && from !== 'react-native') {
      if (props.has('icon') && node.type === 'JSXElement' && !children.some(c => c.type !== 'JSXText' || c.value.trim())
          && !['label','children','accessibilityLabel','aria-label','aria-labelledby',undefined].some(key => props.has(key))) {
        report('action', 'icon-only button has no accessible name. Supply a localized accessibilityLabel describing the action');
      }
      if (literal('tone')?.startsWith?.('danger') && props.has('autoFocus') && literal('autoFocus') !== false) {
        report('confirmation', 'do not autofocus a destructive action. Focus the safe choice or heading');
      }
      const palette = props.get('palette');
      if (palette?.type === 'ObjectExpression' && palette.properties.some(prop =>
        ['primary','surface','ghost','danger-solid','danger-deep','ghost-danger'].includes(prop.key?.name || prop.key?.value)
        && prop.value?.properties?.some(token => token.value?.type === 'StringLiteral' &&
          /^(#|rgba?\(|hsla?\(|oklch\()/i.test(token.value.value)))) {
        report('action', 'feature paints a private button tone. Pass the theme palette and choose a semantic tone');
      }
      if (['style','className','danger','flat','secondary','small'].some(k => props.has(k)) ||
          (literal('tone') && !tones.has(literal('tone'))) ||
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
    // A page or a step inside it never draws its own Back: the Duo's rail already shows one (L-NAV.2).
    if (name !== 'PageBack' && ['label', 'accessibilityLabel', 'aria-label'].some(key => {
      const value = props.get(key);
      return /^back$/i.test(value?.value || '') || /^back(Label)?$/.test(value?.property?.name || '');
    }) && (raw.has(name) || name === 'Button' || name === 'IconButton')) {
      report('navigation', 'separate Back button. Use PageBack, which hides where the device rail shows Back', ['Screen', 'PageBack']);
    }
    if (name === 'DateTimePicker' && file.startsWith('expo/app/') && props.has('trackTime')) {
      report('date', 'standalone picker in native tracking editor');
    }
    const buttons = children.filter(c => ref(c.openingElement?.name).name === 'Button');
    if (buttons.length > 1) {
      const attrs = buttons.flatMap(c => c.openingElement.attributes);
      const danger = attrs.some(a => a.name?.name === 'tone' && a.value?.value?.startsWith?.('danger'));
      // Button defaults to primary. A dynamic tone or spread needs visual review.
      const primary = buttons.filter(button => {
        const values = propsOf(button.openingElement.attributes);
        return values.get('tone')?.value === 'primary' ||
          (!values.has('tone') && !values.has(undefined) && !values.has('secondary') && !values.has('danger'));
      });
      if (danger || attrs.some(a => ['busy','type'].includes(a.name?.name) || a.value?.value === 'surface')) {
        report(danger ? 'confirmation' : 'action', 'independent submit or confirmation bar',
          ['FormSaveBar','frontend/settings/ConfirmDialog','TrackForm']);
      } else if (primary.length > 1) {
        report('action', 'competing primary buttons in one action group. Choose one commit and quiet the secondary action');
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
  // Inspect rendered editor bodies, following local JSX values such as
  // `groupedFooter` into the place where they are actually rendered.
  function actionWords(node, seen = new Set()) {
    if (!node || seen.has(node)) return '';
    seen.add(node);
    if (node.type === 'Identifier') return node.name + ' ' + actionWords(values.get(node.name), seen);
    if (node.type === 'StringLiteral' || node.type === 'JSXText') return node.value;
    if (node.type === 'MemberExpression') return actionWords(node.property, seen);
    return Object.entries(node).filter(([key]) => !ignored.has(key)).flatMap(([, value]) =>
      Array.isArray(value) ? value.map(v => actionWords(v, seen)) : value?.type ? [actionWords(value, seen)] : []).join(' ');
  }
  function actionLabels(node, seen = new Set()) {
    if (!node || seen.has(node)) return [];
    seen.add(node);
    if (['StringLiteral','JSXText'].includes(node.type)) return [node.value.trim()];
    if (node.type === 'Identifier') return values.has(node.name) ? actionLabels(values.get(node.name), seen) : [];
    if (['MemberExpression','OptionalMemberExpression'].includes(node.type)) return [node.property?.name || ''];
    if (node.type === 'ConditionalExpression') return [
      ...actionLabels(node.consequent, new Set(seen)), ...actionLabels(node.alternate, new Set(seen))];
    if (node.type === 'LogicalExpression') return [
      ...actionLabels(node.left, new Set(seen)), ...actionLabels(node.right, new Set(seen))];
    if (node.type === 'BinaryExpression' && node.operator === '+') {
      const left = actionLabels(node.left, new Set(seen)), right = actionLabels(node.right, new Set(seen));
      return left.length && right.length ? [left[0] + right[0]] : [];
    }
    if (node.type === 'JSXElement') return node.children.flatMap(child => actionLabels(child, new Set(seen)));
    if (node.type === 'JSXExpressionContainer') return actionLabels(node.expression, seen);
    return [];
  }
  const reportedActions = new Set();
  function editorActions(node, context = {}, resolving = new Set()) {
    if (!node?.type) return;
    const next = { ...context };
    if (['FunctionDeclaration','FunctionExpression','ArrowFunctionExpression'].includes(node.type)) {
      const name = node.id?.name || '';
      if (name === 'TrackForm' || /EditorSheet$/.test(name)) next.editor = true;
    }
    // Definitions are inspected at their JSX use site, where the placement
    // context is known. A declared button may also be used in a footer.
    if (node.type === 'VariableDeclarator' && (next.editor || next.sheet)) return;
    if (node.type === 'JSXElement') {
      const opening = node.openingElement;
      const name = ref(opening.name).name || '';
      const props = propsOf(opening.attributes);
      const sheet = /(?:PresentationSheet|RatingSheet|ModalSheet|EditorSheet)$/.test(name);
      const boundary = /(?:Header|Toolbar|Footer|ActionBar|Confirmation|ConfirmDialog|Alert)$/.test(name) ||
        /^(?:footer\w*|actions|toolbar\w*|header\w*)$/i.test(styleNameOf(props.get('style')));
      if (sheet) next.sheet = true;
      if (boundary) next.boundary = true;
      const action = ['Button','Pressable','TouchableOpacity','TouchableHighlight','button','EditorActions'].includes(name);
      if (action && (next.sheet || next.editor) && !next.boundary && !reportedActions.has(opening)) {
        const labels = [props.get('label'), props.get('title'), props.get('accessibilityLabel'), props.get('aria-label'), ...node.children]
          .flatMap(v => actionLabels(v)).filter(Boolean);
        const handler = ['onPress','onClick','onSubmit','onSave'].map(k => actionWords(props.get(k))).join(' ');
        const danger = /danger|destructive/i.test(actionWords(props.get('tone'))) || labels.some(label => /^(?:cancel|delete|remove)\b/i.test(label));
        const commit = labels.some(label => /^(?:save(?: changes)?|saving(?:\.{3}|…)?|submit|apply(?: changes)?|(?:save|saving|submit|apply)Label|submitLabel)$/i.test(label)) ||
          (!labels.length && /\b(?:onSubmit|onSave|handleSave|handleSubmit|submit)\b/.test(handler)) || name === 'EditorActions';
        if (commit && !danger) {
          reportedActions.add(opening);
          findings.push({ id: 'action', reason: 'editor commit inside sheet body. Pass the primary action to the sheet header or footer',
            line: opening.loc.start.line, key: 'editor-body-commit' + fingerprint(opening) });
        }
      }
      for (const child of node.children) editorActions(child, next, resolving);
      return;
    }
    if (node.type === 'JSXExpressionContainer' && (next.sheet || next.editor) && !next.boundary) {
      const expand = (value, seen) => {
        if (!value?.type || seen.has(value)) return;
        seen.add(value);
        if (value.type === 'Identifier' && values.has(value.name)) {
          expand(values.get(value.name), seen);
          return;
        }
        if (value.type === 'JSXElement' || value.type === 'JSXFragment') {
          editorActions(value, next, seen);
          return;
        }
        for (const [key, child] of Object.entries(value)) {
          if (ignored.has(key)) continue;
          if (Array.isArray(child)) child.forEach(v => expand(v, seen));
          else if (child?.type) expand(child, seen);
        }
      };
      expand(node.expression, new Set(resolving));
      return;
    }
    for (const [key, child] of Object.entries(node)) {
      if (ignored.has(key)) continue;
      if (Array.isArray(child)) child.forEach(v => editorActions(v, next, resolving));
      else if (child?.type) editorActions(child, next, resolving);
    }
  }
  editorActions(program);
  findings.push(
    ...headingFindings(program, file, fingerprint), ...rowFindings(program, file, fingerprint),
    ...typeFindings(program, file, fingerprint).map(issue => ({ ...issue, id: 'typography' })),
    ...colorFindings(program, file, fingerprint),
    ...navigationFindings(program, file, fingerprint).map(issue => ({ ...issue, id: 'navigation' })),
    ...choiceFindings(program, file, fingerprint), ...surfaceFindings(program, file, fingerprint),
    ...toolbarIssues(toolbarFindings(program, file, fingerprint)),
  );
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
  // Handing an existing control to the shared corner (F-SHAPE) doesn't make it a new one.
  const corner = tag => tag.replace(/(?<![\w:-])(?:ui-corner|rounded(?:-(?:md|lg|xl|2xl|3xl))?)(?![\w-])/g, 'ui-corner');
  return current.filter(([id, , text]) => {
    const i = old.findIndex(([family, , tag]) => family === id && corner(tag) === corner(text));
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

export function describe(file, {line, id, reason}, patterns) {
  const loaded = patterns[id]?.owners ? null : design();
  const owners = patterns[id]?.owners || loaded?.index.records[id]?.owners;
  if (!owners && loaded?.contracts.has(id))
    return `${file}:${line}: ${reason}. Follow ${id}. Run npm run ui:find -- ${id}`;
  if (!owners) throw new Error('Unknown UI family or presentation record ' + id);
  const names = Object.values(owners).flat().join(', ');
  return `${file}:${line}: ${reason}. Reuse or extend ${names}. Run npm run ui:find -- ${id}`;
}

export function designDecisionErrors(file, decision, patterns, evidence, renderedNames) {
  if (!Array.isArray(decision?.families) || !decision.families.length ||
      !decision.families.every(id => Object.hasOwn(patterns, id)) ||
      !decision.reuse?.trim() || !['composition','extension','new'].includes(decision.kind) ||
      (decision.kind === 'new' && !decision.gap?.trim())) {
    return [`${file}: run npm run ui:find and register design.families, kind, reuse and any new control gap`];
  }
  const errors = [];
  const names = renderedNames ?? decision.families.flatMap(id => Object.values(patterns[id].owners || {}).flat());
  const reuse = decision.reuse.trim();
  if (!names.some(name => reuse.split(/[^a-zA-Z0-9_]+/).includes(name)) ||
      reuse.split(/\s+/).length < 4 || /^(todo|tbd|n\/a|placeholder)\b/i.test(reuse)) {
    errors.push(`${file}: design.reuse must name a selected API (${names.join(', ')}) and the job it performs`);
  }
  if (decision.kind === 'new' && !decision.families.some(id => Object.hasOwn(patterns[id].owners || {}, file))) {
    errors.push(`${file}: a new interaction needs an explicit owner proposal and independent design review`);
  }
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
      const names = adoption(syntax(read(file)), file, patterns).map(use => use.name);
      errors.push(...designDecisionErrors(file, entry.design, patterns, evidence, names));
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


// Intent comes before control choice. These are starting points, never a
// set of required imports or a second list of approved implementations.
const tasks = {
  preference: {
    families: ['group','selection','action','feedback'],
    decide: 'Is this a reversible binary preference, an exclusive choice or a command?',
    compose: 'For a default audience show the current value with GroupedSelectRow. Save on selection or stage it with the other preferences. Use FormSaveBar only for the staged model.',
    prove: 'Change private to shared. Restore the previous value on failure or retain a marked unsaved draft. Check reopening and a long translated option.',
  },
  management: {
    families: ['group','selection','sheet','confirmation'],
    decide: 'Which action is frequent? Which action can lose data? Trace the existing permissions, callbacks and identifiers first.',
    compose: 'For episodes put title and runtime on one row, Edit on activation and alternatives in a visible sibling menu. Add once above the collection. Preserve history when removing an episode.',
    prove: 'Verify empty, loading, paging, disabled and error states. Menu activation must not open Edit. Back returns to the same row and scroll offset.',
  },
  editor: {
    families: ['sheet','group','action','feedback'],
    decide: 'Is this a bounded edit or a destination with its own history? Is the data already supported by TrackForm?',
    compose: 'Show identity, required fields, then optional details. Keep one scroll owner and one completion action. Use a substep for a picker. Preserve the draft on failure.',
    prove: 'Open with the keyboard visible, change a field, cancel, retry after a failure, then save once and verify the persisted value.',
  },
  tracking: {
    families: ['tracking','date','rating','markdown'],
    decide: 'Which fields are supported and what do missing, cleared and zero mean for this media type?',
    compose: 'Start with the existing tracking model. Supply values, transport and platform pickers. Do not duplicate the form for a shorter workflow.',
    prove: 'Try a partial entry, an invalid date, an explicitly empty end date, an unrated record and reopening a saved draft.',
  },
  browse: {
    families: ['navigation','media','selection','feedback'],
    decide: 'Does the user scan peers, filter a collection or inspect one item?',
    compose: 'Keep navigation and query stable. Use shelves for previews, a measured grid for browsing and a destination for detail. Separate filters from per-item actions.',
    prove: 'Resize across rail positions without losing the selected filter, visible item or menu anchor. Compare empty library with no matches.',
  },
  novel: {
    families: [],
    decide: 'Name the outcome, object, frequency, reversibility and input modes. Sketch the shortest path and the failure path.',
    compose: 'Compare two existing compositions on the same task. Prototype the missing behavior in isolation. Specify semantic props, platform responsibilities and a retirement path before adding an owner.',
    prove: 'Bring both alternatives, the unmet constraint, real consumers and state comparisons to independent review. Registration alone gives no design authority.',
  },
};

export function planInteraction(task, patterns, source = file => existsSync(file) ? read(file) : '') {
  const plan = Object.hasOwn(tasks, task) && tasks[task];
  if (!plan) return null;
  const lines = [plan.decide, plan.compose, plan.prove];
  for (const id of plan.families) {
    const p = patterns[id];
    lines.push('• ' + id + ' · ' + p.example + ' · npm run ui:find -- ' + id, '  ' + p.choose);
  }
  const incoming = [
    ['management','frontend/ui/GroupedRows.jsx','ManagementRow'],
    ['editor','frontend/ui/MediaCardFormControls.jsx','EditorActions'],
    ['preference','frontend/ui/SelectField.jsx','SelectOption'],
    ['tracking','frontend/ui/trackDatePanels.jsx','TrackTimeSteppers'],
  ];
  for (const [intent,file,name] of incoming) {
    if (intent !== task) continue;
    const present = namedExports(source(file)).includes(name);
    lines.push(present ? 'Inspect ' + name + ' in ' + file + ' before extending it.' :
      name + ' is absent here. Inspect #2457 for the proposed API. Do not import missing exports or copy the draft.');
  }
  lines.push('iOS · system navigation, native picker or menu, safe insets and Dynamic Type.',
    'Android · Material controls where available, system Back, keyboard insets and TalkBack.',
    'Web · real links and form submission, visible focus, keyboard traversal and focus return.',
    'Trace actual imports. Run npm run ui:review against the PR base. Declare only changed direct families.');
  return lines.join('\n');
}

// Intent (the task) and arrangement (layout or section) are separate axes.
export function runPlan(args, patterns) {
  const rest = [...args];
  const option = flag => {
    const at = rest.indexOf(flag);
    return at < 0 ? undefined : rest.splice(at, 2)[1] ?? '';
  };
  const layout = option('--layout');
  const section = option('--compose');
  const [task, ...extra] = rest;
  const loaded = design();
  const choices = 'Tasks: ' + Object.keys(tasks).join(' | ') +
    '\nLayouts (--layout): ' + Object.keys(loaded.index.layouts).join(' | ') +
    '\nSections (--compose): ' + Object.keys(loaded.index.sections).join(' | ');
  if (extra.length || task?.startsWith('--')) return { error: 'Unknown argument. ' + choices };
  if (section !== undefined) {
    if (task || layout !== undefined) return { error: '--compose plans one section; do not combine it with a task or --layout.' };
    const output = composePlan(section, loaded);
    return output ? { output } : { error: 'Unknown section. ' + choices };
  }
  const parts = [];
  if (task) {
    const plan = planInteraction(task, patterns);
    if (!plan) return { error: 'Choose a task: npm run ui:plan -- ' + Object.keys(tasks).join(' | ') };
    parts.push(plan);
  }
  if (layout !== undefined) {
    const plan = layoutPlan(layout, loaded);
    if (!plan) return { error: 'Unknown layout. ' + choices };
    parts.push(plan);
  } else if (task) {
    parts.push(taskDesign(task, tasks[task].families, loaded));
  }
  return { output: parts.join('\n') || choices };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const { patterns } = parseRegistry(read('docs/ui/architecture-registry.json'));
  if (process.argv[2] === '--plan') {
    const { output, error } = runPlan(process.argv.slice(3), patterns);
    if (error) console.error(error);
    else console.log(output);
    process.exitCode = error ? 1 : 0;
  } else if (process.argv[2] === '--audit') {
    if (process.argv.length !== 5) throw new Error('Usage: npm run ui:audit -- <base> <head>');
    const issues = auditRange(process.argv[3], process.argv[4], patterns);
    console.log(issues.join('\n') || 'No added competing constructs detected. Check the actual interaction and evidence.');
    process.exit(issues.length ? 1 : 0);
  } else if (process.argv[2] === '--inventory') {
    const source = JSON.parse(readFileSync(0, 'utf8'));
    const policy = createHash('sha256').update(read('scripts/ui_patterns.mjs')).update(JSON.stringify(patterns))
      .update(JSON.stringify([...webAdapters].sort()))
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
    const reference = referenceReader();
    const references = Object.fromEntries(Object.entries(patterns).map(([id, p]) => [id, reference(id, p).status]));
    process.stdout.write(JSON.stringify({ patterns, files: result, policy, references }));
  } else {
    const query = process.argv.slice(2).join(' ').trim().toLowerCase();
    const loaded = design();
    const contract = findContract(query, loaded);
    if (contract) {
      if (contract.error) console.error(contract.error);
      else console.log(contract.text);
      process.exit(contract.error ? 1 : 0);
    }
    const reference = referenceReader();
    const records = matchRecords(query, loaded);
    const hits = Object.hasOwn(patterns, query) ? [[query, patterns[query]]] :
      Object.entries(patterns).filter(([id, p]) => {
        const terms = [id, ...Object.keys(p.owners), ...Object.values(p.owners).flat(),
          p.use, p.platforms, p.avoid, ...(p.search || [])].join(' ').toLowerCase();
        return query.split(/\s+/).every(t => terms.includes(t));
      });
    // A family name asks for that family; a record name asks for its guidance first.
    const shown = Object.hasOwn(patterns, query) ? [] : records.hits;
    if (!hits.length && !shown.length) {
      console.error('No match. Run npm run ui:plan -- novel and compare these families:', Object.keys(patterns).join(', '));
      console.error('Presentation records:', Object.keys(loaded.index.records).join(', '));
      process.exitCode = 1;
    }
    for (const id of shown) console.log(recordText(id, loaded));
    for (const [id, p] of hits) {
      // Beside an exact record the other families are only pointers.
      if (records.exact && shown.length && id !== query) continue;
      console.log(`\n${id} — ${p.use}`);
      for (const [file, names] of Object.entries(p.owners)) console.log(' ', file, names.join(', '));
      const { status, digest } = reference(id, p);
      console.log('  ' + p.choose);
      console.log('  Inspect', p.example, '·', status);
      console.log('  ' + p.platforms, '\n  Avoid', p.avoid, '\n  Check ·', p.check);
      if (query === id) console.log('  Reference fingerprint', digest);
      console.log('  Candidates: npm run ui:inventory -- --family', id);
      if (p.gallery) {
        console.log('  Dashboard: python3 scripts/expo_dashboard.py --worktree');
        console.log('  Expo (from expo/): EXPO_PUBLIC_INTERACTION_PREVIEW=' + p.gallery + ' npx expo start');
      }
      console.log(familyDesign(id, loaded, hits.length === 1));
    }
    if (records.exact && shown.length && hits.length) {
      console.log('\nRelated families: ' + hits.map(([id]) => 'npm run ui:find -- ' + id).join(' · '));
    }
    if (Object.hasOwn(loaded.index.layouts, query)) console.log('\nPage layout: npm run ui:plan -- --layout ' + query);
    if (hits.length || shown.length) console.log('\n' + loaded.index.platform_reminder);
  }
}
