// Static checks only cover explicit toolbar ownership and rendered controls.
// Geometry, system menus and dynamic collections require runtime evidence.
const ignored = new Set(['start', 'end', 'loc', 'extra', 'leadingComments', 'trailingComments', 'innerComments', 'comments']);
const triggers = new Set(['Button', 'IconButton', 'SelectField', 'GroupedSelectRow', 'ToolbarMenu',
  'MenuButton', 'ActionMenu', 'FilterTrigger', 'Trigger', 'Chip', 'FilterChip', 'Pressable', 'button', 'select']);
const menus = new Set(['DropdownMenu', 'Menu', 'Popover', 'Modal', 'ModalSheet', 'ActionSheet']);
const headings = new Set(['Heading', 'SectionHeading', 'PageHeading', 'ListHeading', 'Title']);

function walk(node, visit) {
  if (!node?.type) return;
  visit(node);
  for (const [key, child] of Object.entries(node)) {
    if (ignored.has(key)) continue;
    if (Array.isArray(child)) child.forEach(value => walk(value, visit));
    else if (child?.type) walk(child, visit);
  }
}

function attributes(node) {
  return new Map((node?.attributes || []).filter(a => a.type === 'JSXAttribute')
    .map(a => [a.name.name, a.value?.expression || a.value || { type: 'BooleanLiteral', value: true }]));
}
const literal = node => ['StringLiteral', 'NumericLiteral', 'BooleanLiteral'].includes(node?.type) ? node.value : undefined;
const tag = node => node?.name?.name || node?.name?.property?.name || '';
const label = props => ['label', 'title', 'accessibilityLabel', 'aria-label', 'id'].map(key => literal(props.get(key)))
  .find(value => typeof value === 'string') || '';

function inspect(program, file, fingerprint, advisory) {
  const aliases = new Map();
  walk(program, node => {
    if (node.type === 'ImportDeclaration') for (const spec of node.specifiers)
      if (spec.imported) aliases.set(spec.local.name, spec.imported.name);
    if (node.type === 'VariableDeclarator' && node.id.name && node.init?.name && aliases.has(node.init.name))
      aliases.set(node.id.name, aliases.get(node.init.name));
  });
  const name = opening => aliases.get(tag(opening)) || tag(opening);
  const role = props => literal(props.get('accessibilityRole')) || literal(props.get('role'));
  const isToolbar = opening => {
    const props = attributes(opening);
    return role(props) === 'toolbar' || /(?:^|-)toolbar$/.test(literal(props.get('testID')) || '') ||
      ['view', 'selection'].includes(literal(props.get('variant')));
  };
  const toolbarKind = opening => {
    const props = attributes(opening);
    const variant = literal(props.get('variant'));
    if (variant === 'view' || variant === 'selection') return variant;
    if (literal(props.get('testID')) === 'stats-toolbar') return 'view';
    if (/(?:^|\/)BulkActionBar\.(?:web|native)\.[jt]sx?$/.test(file)) return 'selection';
    return null;
  };
  const menuTrigger = opening => name(opening) === 'Menu' && attributes(opening).has('id');
  const isTrigger = opening => menuTrigger(opening) || (name(opening) === 'Pressable'
    ? ['button', 'combobox'].includes(role(attributes(opening))) || attributes(opening).has('onPress')
    : triggers.has(name(opening)));
  function textLabel(element) {
    const explicit = label(attributes(element.openingElement));
    if (explicit) return explicit;
    return element.children.filter(c => c.type === 'JSXText').map(c => c.value.trim()).join(' ').trim();
  }
  const findings = [];
  function report(id, reason, node, key) {
    findings.push({ id, reason, line: node.loc.start.line, key: key + fingerprint(node) });
  }
  function controls(owner) {
    const found = [];
    function visit(node, conditional = false) {
      if (!node?.type) return;
      if (node.type === 'JSXElement') {
        const opening = node.openingElement;
        const component = name(opening);
        const props = attributes(opening);
        if (isToolbar(opening) || (menus.has(component) && !menuTrigger(opening)) || headings.has(component)) return;
        if (isTrigger(opening)) {
          if (literal(props.get('disabled')) !== true) found.push({ opening, props, label: textLabel(node), conditional });
          return;
        }
        node.children.forEach(child => visit(child, conditional));
        return;
      }
      if (node.type === 'ConditionalExpression') {
        const test = literal(node.test);
        if (typeof test === 'boolean') visit(test ? node.consequent : node.alternate, conditional);
        else { visit(node.consequent, true); visit(node.alternate, true); }
        return;
      }
      if (node.type === 'LogicalExpression') {
        const left = literal(node.left);
        if (typeof left === 'boolean') {
          if ((node.operator === '&&' && left) || (node.operator === '||' && !left)) visit(node.right, conditional);
        } else visit(node.right, true);
        return;
      }
      if (node.type === 'JSXExpressionContainer') visit(node.expression, conditional);
      if (node.type === 'JSXFragment') node.children.forEach(child => visit(child, conditional));
      // Calls, maps and imported components have unknown render ownership.
    }
    owner.children.forEach(child => visit(child));
    return found;
  }
  function zeroCondition(test) {
    const expr = JSON.stringify(test, (key, value) => ignored.has(key) ? undefined : value);
    const selection = /selected|selection|\bcount\b/i.test(expr);
    return selection && ((test?.type === 'BinaryExpression' && ['===', '=='].includes(test.operator) &&
      (literal(test.right) === 0 || literal(test.left) === 0)) ||
      (test?.type === 'UnaryExpression' && test.operator === '!' &&
       test.argument?.type === 'MemberExpression' && test.argument.property?.name === 'length'));
  }
  function visit(node, zero = false) {
    if (!node?.type) return;
    if (node.type === 'LogicalExpression' && node.operator === '&&') {
      visit(node.right, zero || zeroCondition(node.left));
      visit(node.left, zero);
      return;
    }
    if (node.type === 'ConditionalExpression' && zeroCondition(node.test)) {
      visit(node.consequent, true);
      visit(node.alternate, zero);
      return;
    }
    if (node.type === 'JSXElement') {
      const opening = node.openingElement;
      const props = attributes(opening);
      const component = name(opening);
      if (isToolbar(opening)) {
        const kind = toolbarKind(opening);
        const selection = kind === 'selection';
        const items = controls(node);
        const commands = items.filter(item => !/^(close|cancel|deselect all|more|more actions|overflow)$/i.test(item.label));
        const certain = commands.filter(item => !item.conditional);
        const filters = items.some(item => /^filters?(?:\b|$)/i.test(item.label));
        const clear = items.filter(item => /^(clear all filters|clear filters)$/i.test(item.label) ||
          (filters && /^clear$/i.test(item.label)));
        if (!kind) {
          if (advisory) report('toolbar', 'Toolbar ownership needs review', opening, 'toolbar-owner');
        } else if (!selection && !advisory) {
          for (const item of clear) report('toolbar', 'Clear belongs at the end of the Filters menu', item.opening, 'toolbar-clear');
          if (certain.length > 3) report('toolbar', 'View toolbar has more than three independent controls', opening,
            'toolbar-count' + certain.map(item => fingerprint(item.opening)).join(''));
        }
        if (selection && !advisory) {
          if (certain.length > 3) report('toolbar', 'Selection toolbar has more than three direct commands', opening,
            'toolbar-bulk-count' + certain.map(item => fingerprint(item.opening)).join(''));
          if (zero && certain.length) report('toolbar', 'Bulk commands are visible with zero selected items', opening, 'toolbar-zero');
        }
        if (kind && advisory) {
          if (certain.length <= 3 && commands.length > 3)
            report('toolbar', 'Conditional controls may exceed three; verify active states', opening, 'toolbar-conditional');
          const heights = certain.map(item => {
            const style = item.props.get('style') || item.props.get('attrs');
            const height = style?.properties?.find(p => (p.key?.name || p.key?.value) === 'height');
            return literal(height?.value);
          }).filter(value => typeof value === 'number');
          if (new Set(heights).size > 1)
            report('toolbar', 'Unequal explicit control heights; verify rendered geometry', opening, 'toolbar-heights');
        }
      }
      if (component === 'BulkActionBar' && !advisory) {
        const actions = props.get('actions');
        const count = literal(props.get('count'));
        if ((zero || count === 0) && actions?.type === 'ArrayExpression' && actions.elements.some(Boolean))
          report('toolbar', 'Bulk commands are visible with zero selected items', opening, 'toolbar-zero');
        if (actions?.type === 'ArrayExpression') {
          const direct = actions.elements.filter(action => {
            if (action?.type !== 'ObjectExpression') return false;
            const fields = new Map(action.properties.filter(p => p.type === 'ObjectProperty')
              .map(p => [p.key.name || p.key.value, p.value]));
            return !fields.has('items') && !/^(close|cancel|deselect all|more|more actions|overflow)$/i.test(literal(fields.get('label')) || '');
          });
          if (direct.length > 3) report('toolbar', 'Selection toolbar has more than three direct commands', opening,
            'toolbar-bulk-count' + direct.map(action => fingerprint(action)).join(''));
        }
      }
      const filterMenu = /^(?:FiltersMenu|FilterMenu)$/.test(component) ||
        (menus.has(component) && /^filters?$/i.test(label(props)));
      if (filterMenu && !advisory) {
        const entries = [];
        for (const child of node.children) {
          if (child.type !== 'JSXElement') continue;
          const item = child.openingElement, itemProps = attributes(item);
          if (['DropdownItem', 'MenuItem', 'Button', 'button'].includes(name(item)) &&
              literal(itemProps.get('disabled')) !== true) entries.push(item);
        }
        entries.forEach((item, i) => {
          if (/^clear all filters$/i.test(textLabel({ openingElement: item, children: [] })) && i < entries.length - 1)
            report('toolbar', 'Clear all filters must be the final actionable Filters menu choice', item, 'filter-clear-order');
        });
      }
      node.children.forEach(child => visit(child, zero));
      return;
    }
    for (const [key, child] of Object.entries(node)) {
      if (ignored.has(key)) continue;
      if (Array.isArray(child)) child.forEach(value => visit(value, zero));
      else if (child?.type) visit(child, zero);
    }
  }
  visit(program);
  return findings;
}

export function toolbarFindings(program, file, fingerprint) {
  return inspect(program, file, fingerprint, false);
}

export function toolbarAdvisories(program, file, fingerprint) {
  return inspect(program, file, fingerprint, true);
}
