// Check provider navigation only when a painted owner also contains its changing body.
const ignored = new Set(['loc', 'start', 'end', 'extra', 'comments', 'leadingComments', 'trailingComments', 'innerComments']);
const children = n => Object.entries(n || {}).filter(([k]) => !ignored.has(k))
  .flatMap(([, v]) => Array.isArray(v) ? v : [v]).filter(v => v?.type);
const name = n => ['Identifier', 'JSXIdentifier'].includes(n?.type) ? n.name
  : ['MemberExpression', 'JSXMemberExpression'].includes(n?.type) ? `${name(n.object)}.${name(n.property)}` : '';
const literal = n => ['StringLiteral', 'BooleanLiteral'].includes(n?.type) ? n.value : undefined;
const attr = (n, k) => {
  const a = n.openingElement.attributes.find(a => a.type === 'JSXAttribute' && name(a.name) === k);
  return a?.value?.expression || a?.value;
};

export function navigationFindings(program, file, fingerprint) {
  if (typeof fingerprint !== 'function') throw new TypeError('navigationFindings requires the shared fingerprint');
  const imports = new Map(), bindings = new Map(), findings = [];
  for (const s of program.body || []) {
    if (s.type === 'ImportDeclaration') for (const spec of s.specifiers)
      imports.set(spec.local.name, { symbol: spec.imported?.name, from: s.source.value });
    const d = s.declaration || s;
    if (d.type === 'VariableDeclaration') for (const item of d.declarations)
      if (item.id.type === 'Identifier') bindings.set(item.id.name, item.init);
  }
  const imported = (tag, symbol, source) => imports.get(tag)?.symbol === symbol && source.test(imports.get(tag).from);
  const styleProperty = (n, wanted, seen = new Set()) => {
    if (!n) return undefined;
    if (n.type === 'Identifier') {
      if (seen.has(n.name)) return undefined;
      return styleProperty(bindings.get(n.name), wanted, new Set([...seen, n.name]));
    }
    if (n.type === 'ArrayExpression') return n.elements.reduce((v, x) => {
      if (!x || x.type === 'NullLiteral' || x.type === 'BooleanLiteral') return v;
      const next = styleProperty(x, wanted, seen);
      return next === null ? v : next;
    }, null);
    if (n.type === 'CallExpression' && /\.create$/.test(name(n.callee))) return styleProperty(n.arguments[0], wanted, seen);
    if (n.type === 'MemberExpression' && n.object.type === 'Identifier') {
      const root = bindings.get(n.object.name);
      const obj = root?.type === 'CallExpression' ? root.arguments[0] : root;
      const p = obj?.properties?.find(p => name(p.key) === name(n.property));
      return p ? styleProperty(p.value, wanted, seen) : undefined;
    }
    if (n.type === 'ObjectExpression') {
      let result = null;
      for (const p of n.properties) {
        if (p.type === 'SpreadElement') {
          const next = styleProperty(p.argument, wanted, seen);
          if (next !== null) result = next;
        }
        else if (name(p.key) === wanted) result = p.value;
      }
      return result;
    }
    return undefined;
  };
  const painted = n => {
    const tag = name(n.openingElement.name);
    if (imported(tag, 'GroupSurface', /(?:^|\/)GroupedRows(?:\.[jt]sx?)?$/)) return true;
    const bg = styleProperty(attr(n, 'style'), 'backgroundColor');
    const v = literal(bg), path = name(bg);
    return typeof v === 'string' && /^#(?:[\da-f]{3}|[\da-f]{6}|[\da-f]{3}[1-9a-f]|[\da-f]{6}(?!00)[\da-f]{2})$/i.test(v)
      || /(?:^|\.)(?:surface|surfaceStrong|surfaceMuted|card|panel)$/i.test(path);
  };
  const same = (a, b) => !!a && !!b && fingerprint(a) === fingerprint(b);
  const testsSelection = (n, selected) => {
    if (n.type === 'BinaryExpression' && ['===', '==', '!==', '!='].includes(n.operator))
      return same(n.left, selected) || same(n.right, selected);
    if (n.type === 'SwitchStatement') return same(n.discriminant, selected);
    if (n.type === 'MemberExpression' || n.type === 'Identifier') return same(n, selected);
    return children(n).some(c => testsSelection(c, selected));
  };
  const hasBody = (n, selected) => {
    if (['ConditionalExpression', 'LogicalExpression', 'IfStatement', 'SwitchStatement'].includes(n.type)) {
      const test = n.type === 'SwitchStatement' ? n : n.test || n.left;
      if (testsSelection(test, selected)) return true;
    }
    return children(n).some(c => hasBody(c, selected));
  };
  const walk = (n, ancestors = []) => {
    if (n.type !== 'JSXElement') { children(n).forEach(c => walk(c, ancestors)); return; }
    const tag = name(n.openingElement.name);
    if (imported(tag, 'Tabs', /(?:^|\/)Navigation(?:\.[jt]sx?)?$/)) {
      const nav = literal(attr(n, 'role')) === 'navigation'
        || ancestors.some(a => literal(attr(a, 'role')) === 'navigation');
      const selected = attr(n, 'selected');
      const owner = [...ancestors].reverse().find(a => painted(a) && hasBody(a, selected || {}));
      if (nav && selected && owner && n.openingElement.loc) findings.push({
        id: 'L-NAV.1', reason: 'Place destination tabs outside the painted surface they replace',
        line: n.openingElement.loc.start.line, key: 'L-NAV.1:destination-tabs-in-surface:' +
          fingerprint([selected, owner.openingElement.name])
      });
    }
    for (const c of n.children) walk(c, [...ancestors, n]);
  };
  walk(program);
  return findings;
}
