// Static F-TYPE checks for text whose owner and style can be resolved from source.
import { textRoleTable } from '../frontend/ui/textRoles.js';
const ignored = new Set(['loc', 'start', 'end', 'extra', 'comments', 'leadingComments', 'trailingComments', 'innerComments']);
const children = n => Object.entries(n || {}).filter(([k]) => !ignored.has(k))
  .flatMap(([, v]) => Array.isArray(v) ? v : [v]).filter(v => v?.type);
const name = n => n?.type === 'JSXIdentifier' || n?.type === 'Identifier' ? n.name
  : n?.type === 'JSXMemberExpression' || n?.type === 'MemberExpression' ? `${name(n.object)}.${name(n.property)}` : '';
const literal = n => ['NumericLiteral', 'StringLiteral', 'BooleanLiteral'].includes(n?.type) ? n.value : undefined;
const attr = (n, key) => {
  const a = n.openingElement.attributes.find(a => a.type === 'JSXAttribute' && name(a.name) === key);
  return a ? a.value?.expression || a.value || { type: 'BooleanLiteral', value: true } : undefined;
};
const propName = n => n?.computed ? literal(n.property) : name(n?.property);
const fields = ['fontSize', 'lineHeight', 'fontWeight', 'fontFamily', 'height', 'minHeight', 'maxHeight', 'overflow', 'opacity', 'display', 'fontVariant', 'fontVariantNumeric'];
const denseComment = n => ['leadingComments', 'trailingComments', 'innerComments'].flatMap(k => n?.[k] || [])
  .some(c => /(?:chart axis|heatmap|star digit|rating digit)/i.test(c.value));
const empty = () => ({ values: new Map(), unknown: false, role: null });
const merge = (a, b) => {
  if (b.unknown) { a.values.clear(); a.role = null; }
  if (b.role) a.role = b.role;
  for (const [k, v] of b.values) a.values.set(k, v);
  a.unknown ||= b.unknown;
  return a;
};

export function typeObservations(program, file, fingerprint) {
  if (typeof fingerprint !== 'function') throw new TypeError('typeFindings requires the shared fingerprint');
  const findings = [], review = [], excluded = [], bindings = new Map(), imports = new Map();
  const owners = new WeakMap();
  const indexOwners = (n, owner = file.split('/').at(-1), parent = null) => {
    if (!n) return;
    if (['FunctionDeclaration', 'FunctionExpression', 'ArrowFunctionExpression', 'ObjectMethod'].includes(n.type))
      owner = n.id?.name || (parent?.type === 'VariableDeclarator' ? parent.id.name : name(n.key)) || owner;
    owners.set(n, owner);
    for (const c of children(n)) indexOwners(c, owner, n);
  };
  indexOwners(program);
  for (const statement of program.body || []) {
    if (statement.type === 'ImportDeclaration') for (const s of statement.specifiers) {
      imports.set(s.local.name, { symbol: s.imported?.name || s.local.name, from: statement.source.value });
    }
    const d = statement.declaration || statement;
    if (d.type === 'VariableDeclaration') for (const item of d.declarations) {
      if (item.id.type === 'Identifier') bindings.set(item.id.name, item.init);
    }
  }
  const imported = (n, symbol, source) => {
    const i = imports.get(n); return i?.symbol === symbol && source.test(i.from);
  };
  const textOwner = n => {
    const tag = name(n.openingElement.name);
    return imported(tag, 'Text', /^react-native$/) || imported(tag, 'Title', /(?:^|\/)Title(?:\.[jt]sx?)?$/)
      || ['h1', 'h2', 'h3', 'p'].includes(tag);
  };
  const rolePath = n => {
    if (n?.type !== 'MemberExpression') return null;
    const root = n.object;
    if (root?.type === 'Identifier' && imported(root.name, 'textRoles', /(?:^|\/)textRoles(?:\.(?:web|ios|android))?(?:\.[jt]s)?$/)) {
      const platform = imports.get(root.name).from.match(/textRoles\.(web|ios|android)(?:\.[jt]s)?$/)?.[1];
      return platform ? `${propName(n)}.${platform}` : propName(n);
    }
    if (root?.type === 'MemberExpression' && root.object?.type === 'Identifier'
      && imported(root.object.name, 'textRoleTable', /(?:^|\/)textRoles(?:\.[jt]s)?$/)) return `${propName(root)}.${propName(n)}`;
    return null;
  };
  const resolve = (n, seen = new Set()) => {
    if (!n) return empty();
    const role = rolePath(n);
    if (role) return { values: new Map(['fontSize', 'lineHeight', 'fontWeight'].map(k => [k, { role, node: n }])), unknown: false, role };
    if (n.type === 'Identifier') {
      if (seen.has(n.name) || !bindings.has(n.name)) return { ...empty(), unknown: true };
      return resolve(bindings.get(n.name), new Set([...seen, n.name]));
    }
    if (n.type === 'ArrayExpression') return n.elements.reduce((a, v) => merge(a, resolve(v, seen)), empty());
    if (n.type === 'NullLiteral' || n.type === 'BooleanLiteral') return empty();
    if (n.type === 'CallExpression' && /(?:^|\.)create$/.test(name(n.callee))
      && imported(name(n.callee).split('.')[0], 'StyleSheet', /^react-native$/)) return resolve(n.arguments[0], seen);
    if (n.type === 'MemberExpression') {
      let base = n.object;
      if (base?.type === 'Identifier' && bindings.has(base.name) && !seen.has(base.name)) {
        const b = bindings.get(base.name);
        const object = b?.type === 'CallExpression' && /\.create$/.test(name(b.callee)) ? b.arguments[0] : b;
        const p = object?.properties?.find(p => p.type === 'ObjectProperty' && (name(p.key) || literal(p.key)) === propName(n));
        if (p) {
          const value = resolve(p.value, new Set([...seen, base.name]));
          if (denseComment(p)) for (const v of value.values.values()) v.dense = true;
          return value;
        }
      }
      return { ...empty(), unknown: true };
    }
    if (n.type === 'ObjectExpression') {
      const out = empty();
      for (const p of n.properties) {
        if (p.type === 'SpreadElement') { merge(out, resolve(p.argument, seen)); continue; }
        const k = name(p.key) || literal(p.key);
        if (fields.includes(k)) out.values.set(k, { value: literal(p.value), node: p.value, dense: denseComment(p) || denseComment(p.value) });
      }
      return out;
    }
    return { ...empty(), unknown: true };
  };
  // Compare the attributes that establish this finding. Editing an unrelated
  // label or colour on the same text must not create new typography debt.
  const proofSignature = (signature, reason) => {
    const styleFields = reason.includes('fixed-height') ? ['height', 'minHeight', 'maxHeight']
      : reason.includes('fontSize') || reason.includes('Literal text size') ? ['fontSize']
      : reason.includes('lineHeight') ? ['lineHeight']
      : reason.includes('fontWeight') || reason.includes('weight 700') ? ['fontWeight']
      : ['fontSize', 'lineHeight', 'fontWeight', 'fontFamily'];
    const attrs = reason.includes('scaling is disabled') ? ['allowFontScaling']
      : reason.includes('scaling is capped') ? ['maxFontSizeMultiplier', 'style']
      : reason.includes('fixed-height') ? ['style'] : ['style', 'role', 'accessibilityRole'];
    const styleProof = value => {
      if (!value || typeof value !== 'object') return value;
      if (value.type === 'ObjectExpression') return { ...value, properties: value.properties.filter(p =>
        p.type === 'SpreadElement' || styleFields.includes(name(p.key))) };
      if (value.type === 'ArrayExpression') return { ...value, elements: value.elements.map(styleProof) };
      if (value.type === 'JSXExpressionContainer') return { ...value, expression: styleProof(value.expression) };
      return value;
    };
    const openingProof = opening => ({ ...opening, attributes: opening.attributes?.filter(a =>
      a.type === 'JSXAttribute' && attrs.includes(name(a.name))).map(a =>
      name(a.name) === 'style' ? { ...a, value: styleProof(a.value) } : a) });
    return Array.isArray(signature) ? signature.map(openingProof) : openingProof(signature);
  };
  const report = (id, reason, node, signature, bucket = findings, evidence = undefined) => {
    if (node.loc) bucket.push({ id, reason, line: node.loc.start.line, key: id + reason + owners.get(node) + fingerprint(proofSignature(signature, reason)),
      owner: owners.get(node), ...(evidence ? { evidence } : {}) });
  };
  const numeric = (style, k) => typeof style.values.get(k)?.value === 'number' ? style.values.get(k).value : undefined;
  const walk = (n, ancestors = []) => {
    if (!n) return;
    if (n.type !== 'JSXElement') { children(n).forEach(c => walk(c, ancestors)); return; }
    const tag = name(n.openingElement.name), ownStyle = resolve(attr(n, 'style'));
    const parent = ancestors.at(-1);
    const inherited = empty();
    if (parent?.owner) {
      inherited.role = parent.style.role;
      for (const [k, v] of parent.style.values) if (['fontSize', 'lineHeight', 'fontWeight', 'fontFamily'].includes(k)) inherited.values.set(k, v);
    }
    const style = merge(inherited, ownStyle);
    const owner = textOwner(n), scroll = /(?:^|\.)(?:ScrollView|FlatList|SectionList)$/.test(tag)
      || ['auto', 'scroll'].includes(style.values.get('overflow')?.value);
    const fixed = numeric(style, 'height') ?? (numeric(style, 'minHeight') !== undefined
      && numeric(style, 'minHeight') === numeric(style, 'maxHeight') ? numeric(style, 'minHeight') : undefined);
    const hidden = literal(attr(n, 'hidden')) === true
      || style.values.get('opacity')?.value === 0 || style.values.get('display')?.value === 'none'
      || ancestors.some(a => a.hidden);
    const next = [...(scroll ? [] : ancestors), { tag, fixed: scroll ? undefined : fixed, style, node: n, owner, hidden }];
    if (owner) {
      const content = n.children.filter(c => c.type !== 'JSXText' || c.value.trim());
      const only = content.length === 1 ? content[0] : null;
      const glyphText = only?.type === 'JSXText' ? only.value.trim()
        : only?.type === 'JSXExpressionContainer' ? literal(only.expression) : null;
      const glyph = typeof glyphText === 'string' && /^[✓✕×↑↓←→✗ⓘ▶⤢⛶‹›✦]+$/.test(glyphText);
      if (hidden || glyph) {
        report('F-TYPE.1', hidden ? 'Non-rendered measurement text' : 'Decorative glyph', n.openingElement, n.openingElement, excluded);
        return;
      }
      const scaling = attr(n, 'allowFontScaling');
      if (literal(scaling) === false) report('F-TYPE.2', 'Text scaling is disabled', n.openingElement, n.openingElement);
      const cap = literal(attr(n, 'maxFontSizeMultiplier'));
      const role = style.role;
      const chromeIndex = ancestors.findLastIndex(a => /(?:Chip|Tab|Badge)$/.test(a.tag));
      const chromeRole = /^(?:label|meta|caption)(?:\.|$)/.test(role || '');
      const chrome = chromeIndex >= 0 && chromeRole && imported(tag, 'Text', /^react-native$/)
        && !ancestors.slice(chromeIndex + 1).some(a => /(?:Form|Field|Input|Editor|Title|Heading)$/.test(a.tag))
        && literal(attr(n, 'role')) !== 'heading' && literal(attr(n, 'accessibilityRole')) !== 'header';
      if (typeof cap === 'number' && cap > 0 && (!chrome || cap !== 1.5)) {
        const knownContent = /^(?:display|pageTitle|sectionTitle|sheetTitle|dialogTitle|cardTitle|body|secondary|groupLabel|metric)(?:\.|$)/.test(role || '')
          || imported(tag, 'Title', /(?:^|\/)Title(?:\.[jt]sx?)?$/)
          || literal(attr(n, 'role')) === 'heading' || literal(attr(n, 'accessibilityRole')) === 'header'
          || ancestors.some(a => /(?:Form|Field|Input|Editor)$/.test(a.tag));
        report('F-TYPE.2', knownContent || cap !== 1.5 ? 'Text scaling is capped outside permitted chrome' : 'Text scaling cap ownership needs review',
          n.openingElement, n.openingElement, knownContent || cap !== 1.5 ? findings : review);
      }
      const fixedOwner = [...next].reverse().find(a => a.fixed !== undefined && a.fixed > 0);
      if (fixedOwner) {
        const hints = JSON.stringify([attr(n, 'style'), content], (k, v) => ignored.has(k) ? undefined : v);
        const uncertain = /(?:glyph|icon|initial|caption|bucket|logo|featuredName|cell\.score)/i.test(hints)
          || /"name":"cell"/.test(hints) && /"name":"score"/.test(hints)
          || (only?.type === 'JSXText' && only.value.trim() === 'MB');
        report('F-TYPE.2', uncertain ? 'Fixed-height text role needs review' : 'Text has a fixed-height container', n.openingElement,
          [n.openingElement, fixedOwner.node.openingElement], uncertain ? review : findings,
          { container: fixedOwner.tag, line: fixedOwner.node.loc.start.line, height: fixedOwner.fixed });
      }
      const size = style.values.get('fontSize');
      if (typeof size?.value === 'number' && !role && !size.dense && !denseComment(n.openingElement))
        report('F-TYPE.1', 'Literal text size needs a semantic role', n.openingElement, n.openingElement,
          imported(tag, 'Title', /(?:^|\/)Title(?:\.[jt]sx?)?$/) || literal(attr(n, 'accessibilityRole')) === 'header'
            || literal(attr(n, 'role')) === 'heading' ? findings : review, { fontSize: size.value, owner: tag });
      const causes = [];
      if (style.unknown || [...style.values.values()].some(v => !v.role && v.value === undefined)) causes.push('style');
      if (attr(n, 'allowFontScaling') && literal(attr(n, 'allowFontScaling')) === undefined) causes.push('scaling');
      if (attr(n, 'maxFontSizeMultiplier') && cap === undefined) causes.push('cap');
      if (causes.length) report('F-TYPE.2', 'Dynamic text style or scaling needs rendered evidence', n.openingElement,
        n.openingElement, review, { causes });
      const platform = /\.android\.[jt]sx?$/.test(file) ? 'android' : /\.ios\.[jt]sx?$/.test(file) ? 'ios' : /\.web\.[jt]sx?$/.test(file) ? 'web' : null;
      if (role?.includes('.') && platform && role.split('.')[1] !== platform)
        report('F-TYPE.3', 'Text uses another platform typography ramp', n.openingElement, n.openingElement);
      const [roleName, selectedPlatform] = (role || '').split('.');
      const table = textRoleTable[roleName];
      const expected = table && (selectedPlatform || platform ? [table[selectedPlatform || platform]] : Object.values(table));
      if (expected) for (const field of ['fontSize', 'lineHeight', ...(parent?.owner && !ownStyle.role ? [] : ['fontWeight'])]) {
        const actual = style.values.get(field)?.value;
        if (actual !== undefined && expected.every(v => v && String(actual) !== String(v[field])))
          report('F-TYPE.2', `Text ${field} overrides the platform role`, n.openingElement, n.openingElement);
      }
      if (platform === 'android' && (/(?:Title|Heading)$/.test(tag) || literal(attr(n, 'role')) === 'heading'
        || literal(attr(n, 'accessibilityRole')) === 'header') && String(style.values.get('fontWeight')?.value) === '700')
        report('F-TYPE.3', 'Android headings do not use weight 700', n.openingElement, n.openingElement);
    }
    for (const c of n.children) walk(c, next);
  };
  walk(program);
  return { findings, review, excluded };
}

export function typeFindings(program, file, fingerprint) {
  return typeObservations(program, file, fingerprint).findings;
}
