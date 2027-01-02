import { nameOf, walk, attributes, references } from './ui_check_ast.mjs';

export function rowFindings(program, file, fingerprint) {
  const resolve = references(program);
  const findings = [];
  const messages = {
    'switch-without-row-target': 'Make the whole labelled switch row pressable.',
    'picker-missing-disabled': 'Forward select.disabled to renderPicker.',
    'native-picker-missing-disabled': 'Forward disabled to the native picker control.',
    'duplicate-group-heading': 'Keep one heading for the row group.',
    'explicit-group-divider': 'RowGroup already inserts dividers between its rows.',
    'group-note-inside': 'Place the group explanation below the row group.',
    'ios-picker-omitted': 'Use the iOS system picker for the select row.',
  };
  const report = (id, code, node) => findings.push({
    id, reason: messages[code], line: node.loc.start.line, key: id + code + fingerprint(node),
  });
  const jsxName = element => resolve(element?.openingElement?.name);
  const literal = value => value?.type === 'StringLiteral' ? value.value : undefined;
  // A later spread can replace an earlier explicit picker. Only an absent or
  // explicitly empty final value proves omission.
  const pickerState = opening => {
    let state = 'absent';
    const set = value => {
      const ref = resolve(value);
      state = value?.type === 'NullLiteral' || value?.name === 'undefined' ? 'empty'
        : ref.name === 'renderBrowseSheet' && /AdaptivePresentationSheet/.test(ref.from || '') ? 'wrong' : 'present';
    };
    const spread = value => {
      if (value?.type !== 'ObjectExpression') { state = 'unknown'; return; }
      for (const prop of value.properties) {
        if (prop.type === 'SpreadElement') spread(prop.argument);
        else if (nameOf(prop.key) === 'renderPicker') set(prop.value);
      }
    };
    for (const attr of opening.attributes) {
      if (attr.type === 'JSXSpreadAttribute') spread(attr.argument);
      else if (nameOf(attr.name) === 'renderPicker') set(attr.value?.expression || attr.value);
    }
    return state;
  };
  walk(program, (node, parents) => {
    if (node.type === 'JSXElement') {
      const opening = node.openingElement;
      const target = resolve(opening.name);
      if (target.name === 'RowGroup' && (/GroupedRows(?:\.jsx)?$/.test(target.from || '')
          || (!target.from && file === 'frontend/ui/GroupedRows.jsx'))) {
        const title = literal(attributes(opening).get('title'));
        let headings = title ? 1 : 0;
        const inspectChild = (child, wrapped = false) => {
          if (child.type === 'JSXExpressionContainer') {
            if (['JSXElement', 'JSXFragment'].includes(child.expression.type)) inspectChild(child.expression, wrapped);
            return;
          }
          if (child.type === 'JSXFragment') {
            for (const part of child.children) inspectChild(part, true);
            return;
          }
          if (child.type !== 'JSXElement') return;
          const childTarget = jsxName(child);
          const name = childTarget.name;
          const groupComponent = /GroupedRows(?:\.jsx)?$/.test(childTarget.from || '') || file === 'frontend/ui/GroupedRows.jsx';
          const attrs = attributes(child.openingElement);
          if (name === 'RowGroup') return;
          if (name === 'View') {
            for (const part of child.children) inspectChild(part, true);
            return;
          }
          // RowGroup inserts a divider before each direct child after the
          // first. Dividers inside a fragment may separate its own rows.
          if (groupComponent && name === 'RowDivider' && !wrapped) report('group', 'explicit-group-divider', child);
          if (groupComponent && name === 'GroupNote') report('group', 'group-note-inside', child);
          const textContent = child.children.some(part => part.type === 'JSXText' && part.value.trim()
            || part.type === 'JSXExpressionContainer' && literal(part.expression));
          const heading = (groupComponent && name === 'GroupHeading' && Boolean(literal(attrs.get('title')))) || (name === 'Text' && textContent && (
            literal(attrs.get('accessibilityRole')) === 'header' || literal(attrs.get('role')) === 'heading'));
          if (heading && ++headings > 1) report('group', 'duplicate-group-heading', child);
        };
        for (const child of node.children) inspectChild(child);
      }
      if (target.name === 'GroupedSelectRow' && /(?:^|\/)\w+\.ios\.[jt]sx$/.test(file)
          && /GroupedRows(?:\.jsx)?$/.test(target.from || '')) {
        if (['absent', 'empty', 'wrong'].includes(pickerState(opening))) {
          report('selection', 'ios-picker-omitted', node);
        }
      }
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
      const grouped = elements.some(parent =>
        (jsxName(parent).name === 'GroupedRow' && attributes(parent.openingElement).has('label'))
        || (jsxName(parent).name === 'RowGroup' && /GroupedRows(?:\.jsx)?$/.test(jsxName(parent).from || '')
          && attributes(opening).has('accessibilityLabel')));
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
        if (child.type !== 'JSXOpeningElement' || !['Menu', 'Picker', 'SelectField', 'CustomSearchPicker'].includes(resolve(child.name).name)) return;
        const attrs = attributes(child);
        forwarded.push(Boolean((attrs.get('disabled')?.name === 'disabled' && keys.includes('disabled'))
          || (rest && child.attributes.some(a => a.type === 'JSXSpreadAttribute' && a.argument.name === rest))));
      });
      if (!guarded && (!forwarded.length || forwarded.some(value => !value))) report('selection', 'native-picker-missing-disabled', fn);
    }
  });
  return findings;
}
