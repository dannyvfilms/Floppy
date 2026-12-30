import { nameOf, walk, attributes, references } from './ui_check_ast.mjs';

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
