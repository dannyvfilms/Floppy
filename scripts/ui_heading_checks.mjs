const ignored = new Set(['start', 'end', 'loc', 'extra', 'leadingComments', 'trailingComments', 'innerComments', 'comments']);
const functions = new Set(['FunctionDeclaration', 'FunctionExpression', 'ArrowFunctionExpression', 'ObjectMethod', 'ClassMethod']);
const sheets = new Set(['RatingSheet', 'AdaptivePresentationSheet', 'ModalSheet']);
const screens = new Set(['Screen', 'Page', 'PageScreen']);
const sections = new Set(['PageSection', 'Section', 'RowGroup', 'GroupSurface', 'StatisticsSectionHeading', 'RailTitle']);
const headings = new Set(['PageHeading', 'SectionHeading', 'Title', 'StatisticsSectionHeading', 'GroupHeading', 'RailTitle', 'ListHeader', 'h1', 'h2', 'h3']);
const children = node => Object.entries(node || {}).filter(([key]) => !ignored.has(key))
  .flatMap(([, value]) => Array.isArray(value) ? value : [value]).filter(value => value?.type);
const clean = node => JSON.stringify(node, (key, value) => ignored.has(key) ? undefined : value);
const jsxName = node => node?.type === 'JSXIdentifier' ? node.name : node?.type === 'JSXMemberExpression' ? jsxName(node.property) : '';
const attribute = (node, name) => {
  const attr = node.openingElement.attributes.find(a => a.type === 'JSXAttribute' && a.name.name === name);
  return attr ? attr.value?.expression || attr.value || { type: 'BooleanLiteral', value: true } : null;
};
const textValue = node => node && ['StringLiteral', 'Literal'].includes(node.type) ? node.value : null;

export function headingFindings(program, file, fingerprint) {
  if (typeof fingerprint !== 'function') throw new TypeError('headingFindings requires the shared fingerprint');
  const findings = [];
  const imports = new Map();
  const localComponents = new Map();
  for (const statement of program.body || []) {
    if (statement.type === 'ImportDeclaration') for (const spec of statement.specifiers) {
      imports.set(spec.local.name, spec.imported?.name || spec.local.name);
    }
    const declaration = statement.type === 'ExportNamedDeclaration' || statement.type === 'ExportDefaultDeclaration'
      ? statement.declaration : statement;
    if (declaration?.type === 'FunctionDeclaration' && declaration.id) localComponents.set(declaration.id.name, declaration);
    if (declaration?.type === 'VariableDeclaration') for (const item of declaration.declarations) {
      if (item.id.type === 'Identifier' && functions.has(item.init?.type)) localComponents.set(item.id.name, item.init);
    }
  }
  const resolveName = (node, aliases = new Map()) => {
    let name = jsxName(node);
    const seen = new Set();
    while (aliases.get(name)?.type === 'Identifier' && !seen.has(name)) {
      seen.add(name);
      name = aliases.get(name).name;
    }
    return imports.get(name) || name;
  };
  const expression = (node, aliases, seen = new Set()) => {
    if (!node) return '';
    if (node.type === 'Identifier' && aliases.has(node.name) && !seen.has(node.name)) {
      return expression(aliases.get(node.name), aliases, new Set([...seen, node.name]));
    }
    if (node.type === 'Identifier') return 'id:' + node.name;
    if (node.type === 'StringLiteral') return 'text:' + node.value.trim().replace(/\s+/g, ' ').toLowerCase();
    if (node.type === 'TemplateLiteral' && !node.expressions.length) return 'text:' + node.quasis[0].value.cooked.trim().replace(/\s+/g, ' ').toLowerCase();
    return clean(node);
  };
  const localAliases = (root, inherited) => {
    const aliases = new Map(inherited);
    const scan = node => {
      if (node !== root && functions.has(node.type)) return;
      if (node.type === 'VariableDeclarator' && node.id.type === 'Identifier' && node.init &&
          ['Identifier', 'MemberExpression', 'StringLiteral', 'TemplateLiteral'].includes(node.init.type)) aliases.set(node.id.name, node.init);
      children(node).forEach(scan);
    };
    scan(root);
    return aliases;
  };
  const compatible = (a, b) => ![...a].some(([condition, branch]) => b.has(condition) && b.get(condition) !== branch);
  const conditions = (map, test, branch, aliases) => {
    let inverse = false;
    if (test?.type === 'UnaryExpression' && test.operator === '!') { inverse = true; test = test.argument; }
    const next = new Map(map);
    if (test) next.set(expression(test, aliases), inverse ? !branch : branch);
    return next;
  };
  const report = (id, reason, node, signature) => {
    if (!node.loc) return;
    findings.push({ id, reason, line: node.loc.start.line, key: id + reason + fingerprint(signature) });
  };
  const titleText = (node, aliases) => {
    const title = attribute(node, 'title') || attribute(node, 'label');
    if (title) return expression(title, aliases);
    const parts = node.children.filter(c => c.type !== 'JSXText' || c.value.trim());
    if (parts.length !== 1) return '';
    const part = parts[0];
    if (part.type === 'JSXText') return 'text:' + part.value.trim().replace(/\s+/g, ' ').toLowerCase();
    if (part.type === 'JSXExpressionContainer') return expression(part.expression, aliases);
    return '';
  };
  // A shared binding or localization key establishes identity. Equal literal
  // strings can name unrelated chart questions and need frame review.
  const titleIdentity = (node, aliases) => {
    let value = attribute(node, 'title') || attribute(node, 'label');
    if (!value) {
      const parts = node.children.filter(c => c.type !== 'JSXText' || c.value.trim());
      value = parts.length === 1 && parts[0].type === 'JSXExpressionContainer' ? parts[0].expression : null;
    }
    const seen = new Set();
    while (value?.type === 'Identifier' && aliases.get(value.name)?.type === 'Identifier' && !seen.has(value.name)) {
      seen.add(value.name);
      value = aliases.get(value.name);
    }
    if (value?.type === 'Identifier') return 'binding:' + value.name;
    if (value?.type === 'MemberExpression') return 'member:' + clean(value);
    if (value?.type === 'CallExpression' && ['t', 'gettext', '_'].includes(value.callee?.name)
      && value.arguments[0]?.type === 'StringLiteral') return 'translation:' + value.arguments[0].value;
    return '';
  };
  const backControl = (node, aliases) => {
    const name = resolveName(node.openingElement.name, aliases);
    if (['PageBack', 'SheetBackButton', 'BackButton'].includes(name)) {
      const only = attribute(node, 'claimOnly');
      return !(only?.type === 'BooleanLiteral' && only.value);
    }
    if (!['Button', 'IconButton', 'Pressable', 'TouchableOpacity', 'button', 'a'].includes(name)) return false;
    const label = ['label', 'accessibilityLabel', 'aria-label', 'title'].map(k => textValue(attribute(node, k))).find(Boolean);
    const child = node.children.find(c => c.type === 'JSXText' && c.value.trim())?.value.trim();
    return /^(back|back to .+|go back)$/i.test(label || child || '');
  };
  const wrappedBack = (node, aliases, seen = new Set()) => {
    if (backControl(node, aliases)) return true;
    const name = resolveName(node.openingElement.name, aliases);
    if (sheets.has(name)) return false;
    const component = localComponents.get(name);
    if (!component || seen.has(name)) return false;
    const visited = new Set([...seen, name]);
    const scan = child => {
      if (!child?.type) return false;
      if (child.type === 'JSXElement') {
        const childName = resolveName(child.openingElement.name, aliases);
        if (sheets.has(childName)) return false;
        if (wrappedBack(child, aliases, visited)) return true;
      }
      if (child !== component && functions.has(child.type)) return false;
      return children(child).some(scan);
    };
    return scan(component);
  };
  const exits = node => node && (['ReturnStatement', 'ThrowStatement'].includes(node.type) ||
    (node.type === 'BlockStatement' && exits(node.body.at(-1))) ||
    (node.type === 'IfStatement' && exits(node.consequent) && exits(node.alternate)));
  const traverse = (node, state) => {
    if (!node?.type) return;
    if (functions.has(node.type) || node.type === 'Program') {
      const aliases = localAliases(node, state.aliases);
      const scope = { headings: [], title: '', kind: 'page' };
      const next = state.jsxDepth ? { ...state, aliases } : {
        ...state, aliases, scope, screen: { backs: [] }, sheet: null, branches: new Map()
      };
      children(node).forEach(child => traverse(child, next));
      return;
    }
    if (node.type === 'BlockStatement') {
      let current = state;
      for (const statement of node.body) {
        traverse(statement, current);
        if (statement.type === 'IfStatement') {
          if (exits(statement.consequent) && !exits(statement.alternate)) {
            current = { ...current, branches: conditions(current.branches, statement.test, false, current.aliases) };
          } else if (exits(statement.alternate) && !exits(statement.consequent)) {
            current = { ...current, branches: conditions(current.branches, statement.test, true, current.aliases) };
          }
        }
        if (exits(statement)) break;
      }
      return;
    }
    if (node.type === 'ConditionalExpression' || node.type === 'IfStatement') {
      traverse(node.test, state);
      traverse(node.consequent, { ...state, branches: conditions(state.branches, node.test, true, state.aliases) });
      traverse(node.alternate, { ...state, branches: conditions(state.branches, node.test, false, state.aliases) });
      return;
    }
    if (node.type === 'LogicalExpression' && node.operator === '&&') {
      traverse(node.left, state);
      traverse(node.right, { ...state, branches: conditions(state.branches, node.left, true, state.aliases) });
      return;
    }
    if (node.type === 'JSXElement') {
      const name = resolveName(node.openingElement.name, state.aliases);
      let { scope, screen, sheet } = state;
      if (sheets.has(name) || screens.has(name) || sections.has(name)) {
        scope = { headings: [], title: '', kind: sheets.has(name) ? 'sheet' : screens.has(name) ? 'page' : 'section' };
        if (sheets.has(name)) {
          sheet = { title: titleText(node, state.aliases), identity: titleIdentity(node, state.aliases) };
          scope.title = sheet.title;
        } else if (screens.has(name)) {
          screen = { backs: [] };
          sheet = null;
        }
      }
      const next = { ...state, scope, screen, sheet, jsxDepth: (state.jsxDepth || 0) + 1 };
      if (wrappedBack(node, state.aliases)) {
        if (sheet) {
          report('sheet', 'sheet content renders Back. Pass back to the sheet presenter', node.openingElement, node.openingElement);
        } else if (screen.backs.some(b => compatible(b, state.branches))) {
          report('navigation', 'multiple Back controls in one screen. Let the shell or PageBack own Back', node.openingElement, node.openingElement);
        }
        screen.backs.push(state.branches);
      }
      const level = attribute(node, 'level');
      const style = attribute(node, 'style');
      const styledHeading = name === 'Text' && style && /(?:\.|")(?:(?:page|section|sheet|header)Title|heading)(?:\b|")/i.test(clean(style));
      const sheetTitleOwner = name === 'Title' && attribute(node, 'size')?.value === 'sheet' && !sheet;
      const isHeading = !sheetTitleOwner && (headings.has(name) || styledHeading || attribute(node, 'accessibilityRole')?.value === 'header' || attribute(node, 'role')?.value === 'heading');
      if (isHeading) {
        const title = titleText(node, state.aliases);
        const pageHeading = ['PageHeading', 'h1'].includes(name) || (level?.value === 1 && attribute(node, 'size')?.value !== 'sheet') || (styledHeading && /pageTitle/i.test(clean(style)));
        const identity = titleIdentity(node, state.aliases);
        if (identity && sheet?.identity === identity) {
          report('sheet', 'sheet content repeats the presenter title. Remove the duplicate heading', node.openingElement, node.openingElement);
        } else if (pageHeading && scope.kind === 'page' && scope.headings.some(h => h.page && compatible(h.branches, state.branches))) {
          report('navigation', 'multiple page titles in one screen. Keep one page heading', node.openingElement, node.openingElement);
        } else if (title && scope.headings.some(h => h.title === title && compatible(h.branches, state.branches))) {
          report('group', 'repeated heading in one section. Keep one heading for the same content', node.openingElement, node.openingElement);
        }
        if (title || pageHeading) scope.headings.push({ title, page: pageHeading, branches: state.branches });
      }
      for (const attr of node.openingElement.attributes) traverse(attr, next);
      for (const child of node.children) traverse(child, next);
      return;
    }
    children(node).forEach(child => traverse(child, state));
  };
  traverse(program, { aliases: new Map(), scope: { headings: [], title: '', kind: 'page' }, screen: { backs: [] }, sheet: null, jsxDepth: 0, branches: new Map() });
  return findings;
}
