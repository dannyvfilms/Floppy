import { nameOf, walk, attributes, references } from './ui_check_ast.mjs';

const unknown = Symbol('unknown');

// Evaluate only side-effect-free literal expressions. Unknown data is left
// for the rendered owner, including values passed through component props.
function evaluator(program) {
  const bindings = new Map();
  const changed = new Set();
  walk(program, node => {
    if (node.type === 'VariableDeclarator' && node.id.type === 'Identifier' && node.init) {
      if (bindings.has(node.id.name)) changed.add(node.id.name);
      bindings.set(node.id.name, node.init);
    }
    if (node.type === 'AssignmentExpression' || node.type === 'UpdateExpression') {
      const target = node.left || node.argument;
      changed.add(target?.type === 'MemberExpression' ? nameOf(target.object) : nameOf(target));
    }
    if (node.type === 'CallExpression' && node.callee.type === 'MemberExpression' &&
      ['push', 'pop', 'shift', 'unshift', 'splice', 'sort', 'reverse'].includes(nameOf(node.callee.property)))
      changed.add(nameOf(node.callee.object));
  });
  function evaluate(node, local = new Map(), seen = new Set()) {
    if (!node || seen.has(node)) return unknown;
    const next = new Set(seen).add(node);
    const ev = n => evaluate(n, local, next);
    if (['StringLiteral', 'NumericLiteral', 'BooleanLiteral'].includes(node.type)) return node.value;
    if (node.type === 'NullLiteral') return null;
    if (node.type === 'JSXExpressionContainer' || node.type === 'TSAsExpression') return ev(node.expression);
    if (node.type === 'Identifier') {
      if (local.has(node.name)) return local.get(node.name);
      if (changed.has(node.name) || !bindings.has(node.name)) return unknown;
      return ev(bindings.get(node.name));
    }
    if (node.type === 'ArrayExpression') {
      const out = [];
      for (const item of node.elements) {
        if (item?.type === 'SpreadElement') {
          const spread = ev(item.argument);
          if (!Array.isArray(spread)) return unknown;
          out.push(...spread);
        } else {
          const value = ev(item);
          if (value === unknown) return unknown;
          out.push(value);
        }
      }
      return out;
    }
    if (node.type === 'ObjectExpression') {
      const out = {};
      for (const prop of node.properties) {
        if (prop.type === 'SpreadElement') {
          const spread = ev(prop.argument);
          if (!spread || spread === unknown || typeof spread !== 'object') return unknown;
          Object.assign(out, spread);
        } else if (prop.type === 'ObjectProperty' && !prop.computed) {
          out[nameOf(prop.key)] = ev(prop.value);
        } else return unknown;
      }
      return out;
    }
    if (node.type === 'MemberExpression' && !node.computed) {
      const object = ev(node.object);
      return object === unknown || object == null ? unknown : object[nameOf(node.property)] ?? unknown;
    }
    if (node.type === 'ConditionalExpression') {
      const test = ev(node.test);
      return test === unknown ? unknown : ev(test ? node.consequent : node.alternate);
    }
    if (node.type === 'LogicalExpression') {
      const left = ev(node.left);
      if (left === unknown) return unknown;
      if (node.operator === '&&') return left ? ev(node.right) : left;
      if (node.operator === '||') return left ? left : ev(node.right);
      if (node.operator === '??') return left == null ? ev(node.right) : left;
    }
    if (node.type === 'UnaryExpression' && node.operator === '!') {
      const value = ev(node.argument);
      return value === unknown ? unknown : !value;
    }
    if (node.type === 'BinaryExpression' && ['===', '!=='].includes(node.operator)) {
      const a = ev(node.left), b = ev(node.right);
      return a === unknown || b === unknown ? unknown : node.operator === '===' ? a === b : a !== b;
    }
    if (node.type === 'CallExpression' && node.callee.type === 'MemberExpression') {
      const array = ev(node.callee.object);
      const method = nameOf(node.callee.property);
      const fn = node.arguments[0];
      if (!Array.isArray(array) || !['map', 'filter'].includes(method) ||
        fn?.type !== 'ArrowFunctionExpression' || fn.params.length !== 1 || fn.params[0].type !== 'Identifier' ||
        fn.body.type === 'BlockStatement') return unknown;
      const results = array.map(item => evaluate(fn.body, new Map([...local, [fn.params[0].name, item]]), next));
      if (results.includes(unknown)) return unknown;
      return method === 'map' ? results : array.filter((_, index) => results[index]);
    }
    return unknown;
  }
  return evaluate;
}

function inspect(program, file, fingerprint) {
  const resolve = references(program);
  const evaluate = evaluator(program);
  const findings = [], advisories = [];
  const add = (list, id, code, reason, node) => list.push({
    id, reason, line: node.loc.start.line, key: id + code + fingerprint(node),
  });
  walk(program, node => {
    if (node.type === 'JSXElement' && resolve(node.openingElement.name).name === 'DropdownMenu') {
      const items = [];
      let uncertain = false;
      for (const child of node.children) {
        if (child.type === 'JSXText' && !child.value.trim()) continue;
        if (child.type === 'JSXExpressionContainer' && child.expression.type === 'JSXEmptyExpression') continue;
        if (child.type !== 'JSXElement') { uncertain = true; break; }
        const kind = resolve(child.openingElement.name).name;
        if (kind === 'DropdownSeparator') { items.push('separator'); continue; }
        if (kind !== 'DropdownItem' || child.openingElement.attributes.some(a => a.type === 'JSXSpreadAttribute')) {
          uncertain = true; break;
        }
        const danger = attributes(child.openingElement).get('danger');
        if (danger === undefined || danger?.type === 'BooleanLiteral' && danger.value === false) items.push('ordinary');
        else if (danger === true || danger?.type === 'BooleanLiteral' && danger.value === true) items.push('danger');
        else { uncertain = true; break; }
      }
      if (!uncertain && items.includes('ordinary') && items.includes('danger')) {
        const first = items.indexOf('danger');
        if (items.slice(first + 1).includes('ordinary') || items[first - 1] !== 'separator')
          add(advisories, 'selection', 'destructive-order',
            'Put destructive menu commands last, after a divider.', node);
      }
    }
    if (node.type !== 'JSXOpeningElement') return;
    const name = resolve(node.name).name;
    const props = attributes(node);
    if (name === 'ViewToggle') {
      // A spread can override options or value. Only evaluate explicit props
      // when no unresolvable spread can replace them.
      if (node.attributes.some(a => a.type === 'JSXSpreadAttribute' && a.argument.type !== 'ObjectExpression')) return;
      const options = evaluate(props.get('options'));
      if (!Array.isArray(options) || options.some(o => !o || typeof o !== 'object' || Array.isArray(o))) return;
      if (options.length > 4) add(advisories, 'selection', 'segment-count',
        `ViewToggle renders ${options.length} wide-screen choices. Review the four-segment default.`, node);
      const value = evaluate(props.get('value'));
      const values = options.map(o => o.value);
      if (options.length && values.every(v => v !== unknown && v !== undefined) &&
        ((props.has('value') && value !== unknown && !values.includes(value)) ||
          (!props.has('value') && values.every(v => v !== undefined)))) {
        add(findings, 'selection', 'missing-current',
          'ViewToggle has no matching value for its wide-screen selection. Pass a current option value.', node);
      }
      if (value !== unknown && values.filter(v => v === value).length > 1) {
        add(findings, 'selection', 'multiple-current',
          'ViewToggle selects multiple peers for one value. Give each option a distinct value.', node);
      }
    }
  });
  return { findings, advisories };
}

export function choiceFindings(program, file, fingerprint) {
  return inspect(program, file, fingerprint).findings;
}
export function choiceAdvisories(program, file, fingerprint) {
  return inspect(program, file, fingerprint).advisories;
}
