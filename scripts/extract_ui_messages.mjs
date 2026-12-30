// Feed static React labels to Django's JavaScript extractor without loading
// application code, rendering components or scanning minified bundles.
import { parse } from '@babel/parser';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';

function* files(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const file = join(dir, entry.name);
    if (entry.isDirectory()) yield* files(file);
    else if (entry.isFile() && /\.(?:[jt]sx?|mjs)$/.test(file)) yield file;
  }
}

function literal(node) {
  if (node?.type === 'StringLiteral') return node.value;
  if (node?.type === 'TemplateLiteral' && !node.expressions.length) return node.quasis[0].value.cooked;
  return undefined;
}

function messages(source) {
  const calls = new Set();
  function label(node) {
    if (!node) return;
    const value = literal(node);
    if (value?.trim()) calls.add(`gettext(${JSON.stringify(value)});`);
    if (node.type === 'ObjectExpression') node.properties.forEach(property => label(property.value));
    if (node.type === 'ArrayExpression') node.elements.forEach(label);
    if (node.type === 'ConditionalExpression') { label(node.consequent); label(node.alternate); }
    if (node.type === 'LogicalExpression') { label(node.left); label(node.right); }
  }
  function visit(node) {
    if (!node || typeof node !== 'object') return;
    if (node.type === 'CallExpression' && node.callee.type === 'Identifier') {
      const [first, second] = node.arguments;
      if (['uiText', 'uiMessage', 'uiLabels', 't', 'translate'].includes(node.callee.name)) label(first);
      if (node.callee.name === 'translated') label(second);
      if (node.callee.name === 'uiCount' && literal(first) && literal(second)) {
        const context = literal(node.arguments[3]);
        const forms = `${JSON.stringify(literal(first))}, ${JSON.stringify(literal(second))}, 2`;
        if (context) calls.add(`npgettext(${JSON.stringify(context)}, ${forms});`);
        else if (!node.arguments[3]) calls.add(`ngettext(${forms});`);
      }
    }
    for (const child of Object.values(node)) {
      if (Array.isArray(child)) child.forEach(visit);
      else if (child?.type) visit(child);
    }
  }
  visit(parse(source, { sourceType: 'module', plugins: ['jsx', 'typescript'] }).program);
  return [...calls];
}

const result = {};
for (const file of files('frontend')) {
  const calls = messages(readFileSync(file, 'utf8'));
  if (calls.length) result[file] = calls;
}
process.stdout.write(JSON.stringify(result));
