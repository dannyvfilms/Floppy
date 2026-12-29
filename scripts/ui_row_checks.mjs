const ignored = new Set(['start', 'end', 'loc', 'extra', 'leadingComments', 'trailingComments', 'innerComments', 'comments']);
const nameOf = node => node?.name || node?.value;

function walk(node, visit, parents = []) {
  if (!node?.type) return;
  visit(node, parents);
  for (const [key, value] of Object.entries(node)) {
    if (ignored.has(key)) continue;
    if (Array.isArray(value)) value.forEach(child => walk(child, visit, [...parents, node]));
    else if (value?.type) walk(value, visit, [...parents, node]);
  }
}

function attributes(node) {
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
function references(program) {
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

export function rowFindings(program, file, fingerprint) {
  const resolve = references(program);
  const findings = [];
  const messages = {
    'switch-without-row-target': 'Make the whole labelled switch row pressable.',
    'picker-missing-disabled': 'Forward select.disabled to renderPicker.',
    'native-picker-missing-disabled': 'Forward disabled to the native picker control.',
  };
  const report = (id, code, node) => findings.push({
    id, reason: messages[code], line: node.loc.start.line, key: id + code + fingerprint(node),
  });
  const jsxName = element => resolve(element?.openingElement?.name);
  walk(program, (node, parents) => {
    if (node.type === 'JSXElement') {
      const opening = node.openingElement;
      const target = resolve(opening.name);
      if (target.name !== 'Switch' || target.from !== 'react-native') return;
      const row = [...parents].reverse().find(parent => {
        if (parent.type !== 'JSXElement') return false;
        const { name } = jsxName(parent);
        const props = attributes(parent.openingElement);
        if (!['Pressable', 'TouchableOpacity', 'TouchableHighlight', 'GroupedRow'].includes(name) || !props.has('onPress')) return false;
        if (name === 'GroupedRow' && props.has('label')) return true;
        let label = false;
        walk(parent, child => {
          if (child.type === 'JSXElement' && ['Text', 'Label', 'BodyText'].includes(jsxName(child).name)) label = true;
          if (child.type === 'JSXText' && child.value.trim()) label = true;
        });
        return label;
      });
      const elements = [...parents].reverse().filter(parent => parent.type === 'JSXElement');
      const grouped = elements.some(parent => jsxName(parent).name === 'GroupedRow' && attributes(parent.openingElement).has('label'));
      const nearest = elements.find(parent => jsxName(parent).name === 'View') || elements.find(parent => ['Pressable', 'TouchableOpacity', 'TouchableHighlight'].includes(jsxName(parent).name));
      let labelled = false;
      if (nearest) walk(nearest, child => {
        if (child.type === 'JSXElement' && ['Text', 'Label', 'BodyText'].includes(jsxName(child).name)) labelled = true;
      });
      const inLabelledRow = grouped || labelled;
      if (!row && inLabelledRow) report('group', 'switch-without-row-target', node);
    }
    if (node.type === 'CallExpression') {
      const callee = node.callee;
      const name = callee.type === 'Identifier' ? callee.name : undefined;
      if (name !== 'renderPicker' || file !== 'frontend/ui/GroupedRows.jsx') return;
      const arg = node.arguments[0];
      if (arg?.type !== 'ObjectExpression') return;
      let forwards = false;
      for (const prop of arg.properties) {
        if (prop.type === 'SpreadElement') {
          if (prop.argument.name === 'select') forwards = true;
        } else if (nameOf(prop.key) === 'disabled') {
          const value = prop.value;
          forwards = value?.type === 'MemberExpression' && value.object.name === 'select' && nameOf(value.property) === 'disabled';
        }
      }
      if (!forwards) {
        report('selection', 'picker-missing-disabled', node);
      }
    }
    if (node.type === 'ExportNamedDeclaration' && /(?:^|\/)SelectRowPicker(?:\.ios)?\.jsx$/.test(file)) {
      const fn = node.declaration;
      if (fn?.type !== 'FunctionDeclaration' || fn.id?.name !== 'renderSelectRowPicker') return;
      const param = fn.params[0];
      const keys = param?.type === 'ObjectPattern' ? param.properties.map(p => nameOf(p.key)) : [];
      const rest = param?.properties?.find(p => p.type === 'RestElement')?.argument?.name;
      const guarded = keys.includes('disabled') && fn.body.body.some(child =>
        child.type === 'IfStatement' && child.test.type === 'Identifier' && child.test.name === 'disabled'
        && (child.consequent.type === 'ReturnStatement' || child.consequent.body?.some(n => n.type === 'ReturnStatement')));
      const forwarded = [];
      walk(fn.body, child => {
        if (child.type !== 'JSXOpeningElement' || !['Menu', 'SelectField', 'CustomSearchPicker'].includes(resolve(child.name).name)) return;
        const attrs = attributes(child);
        forwarded.push(Boolean((attrs.get('disabled')?.name === 'disabled' && keys.includes('disabled'))
          || (rest && child.attributes.some(a => a.type === 'JSXSpreadAttribute' && a.argument.name === rest))));
      });
      if (!guarded && (!forwarded.length || forwarded.some(value => !value))) report('selection', 'native-picker-missing-disabled', fn);
    }
  });
  return findings;
}
