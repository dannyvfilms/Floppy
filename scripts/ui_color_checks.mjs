import {nameOf, walk} from './ui_check_ast.mjs';

const unknown = Symbol('unknown');
const paintKey = /^(?:color|background(?:Color|Image)?|border(?:Top|Right|Bottom|Left|Block|Inline|BlockStart|BlockEnd|InlineStart|InlineEnd)?(?:Color)?|outline(?:Color)?|fill|stroke|tintColor|placeholderTextColor|selectionColor|shadowColor|textShadowColor|boxShadow|textShadow|accentColor)$/;
const hex = /#(?:[\da-f]{8}|[\da-f]{6}|[\da-f]{4}|[\da-f]{3})(?![\da-f\w])/gi;
const nativeHosts = new Set(['Text','View','Pressable','TextInput','ActivityIndicator','Image','Switch','ScrollView']);
const functions = new Set(['FunctionDeclaration','FunctionExpression','ArrowFunctionExpression','ObjectMethod']);
const unwrap = n => ['TSAsExpression','TSTypeAssertion','TSNonNullExpression','TypeCastExpression','ParenthesizedExpression'].includes(n?.type) ? unwrap(n.expression) : n;

function names(pattern) {
  if (!pattern) return [];
  if (pattern.type === 'Identifier') return [pattern.name];
  if (pattern.type === 'RestElement') return names(pattern.argument);
  if (pattern.type === 'AssignmentPattern') return names(pattern.left);
  if (pattern.type === 'ObjectPattern') return pattern.properties.flatMap(p => names(p.value || p.argument));
  if (pattern.type === 'ArrayPattern') return pattern.elements.flatMap(names);
  return [];
}

function declarations(scope) {
  const bindings = new Map();
  const body = scope.type === 'Program' || scope.type === 'BlockStatement' ? scope.body : [];
  if (functions.has(scope.type)) for (const p of scope.params || []) for (const n of names(p)) bindings.set(n, unknown);
  for (let statement of body) {
    if (statement.type === 'ExportNamedDeclaration' || statement.type === 'ExportDefaultDeclaration') statement = statement.declaration;
    if (!statement) continue;
    if (statement.type === 'ImportDeclaration') {
      for (const spec of statement.specifiers) bindings.set(spec.local.name, {
        imported: spec.imported?.name || (spec.type === 'ImportNamespaceSpecifier' ? '*' : 'default'),
        from: statement.source.value,
      });
    } else if (statement.type === 'VariableDeclaration') {
      for (const decl of statement.declarations) for (const n of names(decl.id))
        bindings.set(n, statement.kind === 'const' && decl.id.type === 'Identifier' ? {init:decl.init} : unknown);
    } else if (statement.id?.name) bindings.set(statement.id.name, unknown);
  }
  return bindings;
}

function scopes(parents, mutated) {
  return parents.filter(n => n.type === 'Program' || n.type === 'BlockStatement' || functions.has(n.type))
    .map(n => {
      const map = declarations(n);
      for (const name of mutated) if (map.has(name)) map.set(name, unknown);
      return map;
    });
}

function binding(name, chain) {
  for (let i = chain.length - 1; i >= 0; i--)
    if (chain[i].has(name)) return {value:chain[i].get(name), chain:chain.slice(0, i + 1)};
  return {value:unknown, chain};
}

function resolve(node, chain, seen = new Set()) {
  node = unwrap(node);
  if (!node) return unknown;
  if (node.type === 'StringLiteral' || node.type === 'NumericLiteral' || node.type === 'BooleanLiteral') return node.value;
  if (node.type === 'NullLiteral') return null;
  if (node.type === 'Identifier') {
    const b = binding(node.name, chain);
    if (b.value === unknown || !b.value?.init || seen.has(b.value)) return unknown;
    return resolve(b.value.init, b.chain, new Set([...seen,b.value]));
  }
  if (node.type === 'TemplateLiteral') {
    const values = node.expressions.map(n => resolve(n, chain, seen));
    if (values.some(v => v === unknown || typeof v === 'object')) return unknown;
    return node.quasis.map((q,i) => q.value.cooked + (i < values.length ? String(values[i]) : '')).join('');
  }
  if (node.type === 'BinaryExpression' && node.operator === '+') {
    const a=resolve(node.left,chain,seen), b=resolve(node.right,chain,seen);
    return a === unknown || b === unknown || typeof a === 'object' || typeof b === 'object' ? unknown : a + b;
  }
  if (node.type === 'MemberExpression' || node.type === 'OptionalMemberExpression') {
    const obj=resolve(node.object,chain,seen), key=node.computed ? resolve(node.property,chain,seen) : nameOf(node.property);
    return obj instanceof Map && key !== unknown ? obj.get(key)?.value ?? unknown : unknown;
  }
  if (node.type === 'CallExpression' && node.callee.type === 'MemberExpression'
      && nameOf(node.callee.property) === 'create' && node.callee.object.type === 'Identifier') {
    const b=binding(node.callee.object.name,chain).value;
    if (b?.from === 'react-native' && b.imported === 'StyleSheet') return resolve(node.arguments[0],chain,seen);
    return unknown;
  }
  if (node.type === 'ObjectExpression') {
    const out=new Map();
    for (const prop of node.properties) {
      if (prop.type === 'SpreadElement') {
        const spread=resolve(prop.argument,chain,seen);
        if (!(spread instanceof Map)) { out.clear(); out.uncertain=true; }
        else {
          if (spread.uncertain) { out.clear(); out.uncertain=true; }
          for (const [k,v] of spread) out.set(k,v);
        }
      } else if (prop.type === 'ObjectProperty') {
        const key=prop.computed ? resolve(prop.key,chain,seen) : nameOf(prop.key);
        if (key === unknown || key == null) { out.clear(); out.uncertain=true; }
        else out.set(key,{value:resolve(prop.value,chain,seen),node:prop.value});
      }
    }
    return out;
  }
  if (node.type === 'ArrayExpression') {
    const out=new Map();
    for (const part of node.elements) {
      if (!part) continue;
      const value=resolve(part,chain,seen);
      if (value instanceof Map) {
        if (value.uncertain) { out.clear(); out.uncertain=true; }
        for (const [k,v] of value) out.set(k,v);
      } else if (value !== null && value !== false) { out.clear(); out.uncertain=true; }
    }
    return out;
  }
  if (node.type === 'ConditionalExpression') {
    const test=resolve(node.test,chain,seen);
    return test === unknown ? unknown : resolve(test ? node.consequent : node.alternate,chain,seen);
  }
  return unknown;
}

function hostName(tag, chain) {
  if (tag.type === 'JSXMemberExpression' && tag.object.type === 'JSXIdentifier') {
    const b=binding(tag.object.name,chain).value;
    return b?.from === 'react-native' && b.imported === '*' && nativeHosts.has(tag.property.name)
      ? tag.property.name : null;
  }
  if (tag.type !== 'JSXIdentifier') return null;
  if (/^[a-z]/.test(tag.name)) return tag.name;
  const b=binding(tag.name,chain).value;
  if (b?.init?.type === 'Identifier') {
    const alias=binding(b.init.name,chain).value;
    if (alias?.from === 'react-native' && nativeHosts.has(alias.imported)) return alias.imported;
  }
  if (b?.from === 'react-native' && nativeHosts.has(b.imported)) return b.imported;
  if (b?.imported === 'Icon' && /(?:^|\/)Icon(?:\.\w+)?$/.test(b.from)) return 'Icon';
  return null;
}

export function colorFindings(program, file, fingerprint) {
  const findings=[];
  const mutated = new Set(), aliases = [];
  const rootName = node => node?.type === 'Identifier' ? node.name
    : ['MemberExpression','OptionalMemberExpression'].includes(node?.type) ? rootName(node.object) : null;
  walk(program, node => {
    if (node.type === 'AssignmentExpression' || node.type === 'UpdateExpression') {
      const name = rootName(node.left || node.argument);
      if (name) mutated.add(name);
    }
    if (node.type === 'CallExpression' && node.callee.type === 'MemberExpression'
        && nameOf(node.callee.object) === 'Object' && nameOf(node.callee.property) === 'assign') {
      const name = rootName(node.arguments[0]);
      if (name) mutated.add(name);
    }
    if (node.type === 'VariableDeclarator' && node.id.type === 'Identifier') {
      const root = rootName(node.init);
      if (root) aliases.push([node.id.name, root]);
    }
  });
  for (let changed = true; changed;) {
    changed = false;
    for (const [alias, root] of aliases) if (mutated.has(alias) || mutated.has(root)) {
      if (!mutated.has(alias) || !mutated.has(root)) changed = true;
      mutated.add(alias); mutated.add(root);
    }
  }
  walk(program,(node,parents) => {
    if (node.type !== 'JSXOpeningElement') return;
    const chain=scopes(parents, mutated), host=hostName(node.name,chain);
    if (!host) return;
    const attrs=new Map();
    for (const attr of node.attributes) {
      if (attr.type === 'JSXSpreadAttribute') {
        const spread=resolve(attr.argument,chain);
        if (!(spread instanceof Map)) attrs.clear();
        else for (const [k,v] of spread) attrs.set(k,v);
      } else if (attr.type === 'JSXAttribute') {
        attrs.set(nameOf(attr.name),{value:resolve(attr.value?.expression || attr.value,chain),node:attr.value?.expression || attr.value});
      }
    }
    const style=attrs.get('style')?.value;
    const paint = new Map();
    const channels = property => {
      if (property === 'background') return ['backgroundColor','backgroundImage'];
      if (property === 'border' || property === 'borderColor') return ['Top','Right','Bottom','Left'].map(s => 'border'+s+'Color');
      const side = /^border(Top|Right|Bottom|Left)(?:Color)?$/.exec(property);
      if (side) return ['border'+side[1]+'Color'];
      return [property];
    };
    const put = (property, entry) => {
      if (!paintKey.test(property)) return;
      const value = {property, entry};
      for (const channel of channels(property)) paint.set(channel, value);
    };
    // SVG style properties override presentation attributes.
    if (!attrs.has('style') || style instanceof Map && !style.uncertain) {
      for (const [key,entry] of attrs) {
        if ((host === 'Icon' && key === 'color') || (host === 'ActivityIndicator' && key === 'color')
            || (host === 'TextInput' && ['placeholderTextColor','selectionColor'].includes(key))
            || (['path','circle','rect','svg','line','polygon'].includes(host) && ['fill','stroke'].includes(key)))
          put(key,entry);
      }
    }
    if (style instanceof Map) for (const [property,entry] of style) {
      if (property === 'textShadowColor' && style.get('textShadowRadius')?.value === 0
          && !style.has('textShadowOffset') && !style.uncertain) continue;
      if (property === 'shadowColor' && style.get('shadowOpacity')?.value === 0) continue;
      put(property,entry);
    }
    const paints = [...new Set(paint.values())].map(p=>[p.property,p.entry]);
    for (const [property,entry] of paints) {
      if (!paintKey.test(property) || typeof entry.value !== 'string') continue;
      // URL fragments and embedded image bytes are content, not paint colors.
      const paintValue=entry.value.replace(/url\((?:[^()]|\([^()]*\))*\)/gi,'');
      const matches=[...paintValue.matchAll(hex)].map(m=>m[0]);
      if (!matches.length) continue;
      const id='F-COLOR.1', reason='Raw hex in component paint: '+property;
      const owner=parents.findLast(p=>functions.has(p.type))?.id?.name || 'anonymous';
      findings.push({id,reason,line:node.loc?.start.line || 1,
        key:fingerprint({id,owner,host,property,value:entry.value})});
    }
  });
  return findings;
}
