const ignored = new Set(['start', 'end', 'loc', 'extra', 'leadingComments', 'trailingComments', 'innerComments', 'comments']);
export const nameOf = node => node?.name || node?.value;

export function walk(node, visit, parents = []) {
  if (!node?.type) return;
  visit(node, parents);
  for (const [key, value] of Object.entries(node)) {
    if (ignored.has(key)) continue;
    if (Array.isArray(value)) value.forEach(child => walk(child, visit, [...parents, node]));
    else if (value?.type) walk(value, visit, [...parents, node]);
  }
}

export function attributes(node) {
  const attrs = new Map();
  for (const attr of node?.attributes || []) {
    if (attr.type === 'JSXSpreadAttribute' && attr.argument.type === 'ObjectExpression') {
      for (const prop of attr.argument.properties) if (prop.key) attrs.set(nameOf(prop.key), prop.value);
    } else if (attr.type === 'JSXAttribute') {
      attrs.set(nameOf(attr.name), attr.value?.expression || attr.value || true);
    }
  }
  return attrs;
}

// Resolve imports, namespace members, destructuring and simple local aliases.
// Unknown dynamic expressions are left for runtime review.
export function references(program) {
  const refs = new Map();
  const namespaces = new Map();
  const resolve = node => {
    if (!node) return {};
    if (node.type === 'MemberExpression' || node.type === 'JSXMemberExpression') {
      return { name: nameOf(node.property), from: namespaces.get(nameOf(node.object)) };
    }
    return refs.get(nameOf(node)) || { name: nameOf(node) };
  };
  walk(program, node => {
    if (node.type === 'ImportDeclaration') {
      for (const spec of node.specifiers) {
        const from = node.source.value;
        if (spec.type === 'ImportNamespaceSpecifier' || spec.type === 'ImportDefaultSpecifier') namespaces.set(spec.local.name, from);
        refs.set(spec.local.name, { name: spec.imported?.name || from.split('/').at(-1).split('.')[0], from });
      }
    }
    if (node.type === 'VariableDeclarator' && node.init) {
      const source = node.init.type === 'CallExpression' && node.init.callee.name === 'require' ? node.init.arguments[0]?.value : namespaces.get(node.init.name);
      if (source && node.id.type === 'Identifier') namespaces.set(node.id.name, source);
      if (source && node.id.type === 'ObjectPattern') {
        for (const prop of node.id.properties) if (prop.key && prop.value?.name) refs.set(prop.value.name, { name: nameOf(prop.key), from: source });
      } else if (node.id.type === 'Identifier' && (refs.has(node.init.name) || node.init.type === 'MemberExpression')) {
        refs.set(node.id.name, resolve(node.init));
      }
    }
  });
  return resolve;
}

