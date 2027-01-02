import { nameOf, walk, attributes, references } from './ui_check_ast.mjs';

const groups = new Set(['RowGroup', 'GroupSurface']);
const surfaces = new Set([...groups, 'SettingsCard', 'CardSurface', 'SetupGuide', 'MediaCard', 'BreakdownCard',
  'ProgressCard', 'ProgressShowCard', 'HighlightCard', 'SeerrRequestsCard']);
const boundaries = new Set(['RatingSheet', 'AdaptivePresentationSheet', 'ModalSheet', 'Modal', 'Dialog', 'Sheet']);

function scanSurfaces(program, file, fingerprint) {
  const reference = references(program);
  const resolve = node => reference(node).name;
  const values = new Map();
  walk(program, node => {
    if (node.type === 'VariableDeclarator' && node.id.name && node.init) values.set(node.id.name, node.init);
  });
  function objectProperties(node, seen = new Set()) {
    if (!node || seen.has(node)) return new Map();
    seen.add(node);
    if (node.type === 'Identifier' && values.has(node.name)) return objectProperties(values.get(node.name), seen);
    if (node.type === 'CallExpression' && node.callee.property?.name === 'create') return objectProperties(node.arguments[0], seen);
    if (node.type === 'MemberExpression') return objectProperties(objectProperties(node.object, seen).get(nameOf(node.property)), seen);
    if (node.type === 'ArrayExpression') return new Map(node.elements.flatMap(n => [...objectProperties(n, new Set(seen))]));
    if (node.type === 'ObjectExpression') return new Map(node.properties.filter(p => p.key).map(p => [nameOf(p.key), p.value]));
    return new Map();
  }
  function surface(element) {
    const opening = element.openingElement;
    const name = resolve(opening.name);
    const props = attributes(opening);
    if (name === 'SettingsCard' && props.get('framed')?.value === false) return undefined;
    if (name === 'SetupGuide' && objectProperties(props.get('guide')).get('bare')?.value === true) return undefined;
    return surfaces.has(name) ? name : undefined;
  }
  function painted(element) {
    const opening = element.openingElement;
    if (!['View', 'div', 'section', 'Box'].includes(resolve(opening.name))) return false;
    const style = attributes(opening).get('style');
    const styleNames = [];
    walk(style, node => { if (node.type === 'MemberExpression' && nameOf(node.object) === 'styles') styleNames.push(nameOf(node.property)); });
    const styles = objectProperties(style);
    const named = styleNames.some(name => /^(?:card|group|panel|surface)(?:[A-Z].*)?$/.test(name));
    const inline = style?.type === 'ObjectExpression' && [...styles.keys()].some(key => /^padding(?:$|Horizontal|Vertical)$/.test(key));
    if (!named && !inline) return false;
    const background = styles.get('backgroundColor') || styles.get('background');
    const filled = background && !['transparent', 'none'].includes(background.value);
    const border = styles.has('borderWidth') || styles.has('borderRadius');
    return Boolean(filled && border);
  }
  function certainSection(element) {
    const name = surface(element);
    if (!['RowGroup', 'GroupSurface', 'SettingsCard'].includes(name)) return false;
    const framed = attributes(element.openingElement).get('framed');
    return name !== 'SettingsCard' || framed === undefined || framed === true || framed.type === 'BooleanLiteral' && framed.value === true;
  }
  function documented(element) {
    const comments = [...(element.leadingComments || []), ...(element.openingElement.leadingComments || [])];
    return comments.some(comment => /nest|surface|fram/i.test(comment.value) && /because|so that|needs? to|allows?/i.test(comment.value));
  }
  const findings = [];
  const advisories = [];
  walk(program, (node, parents) => {
    if (node.type !== 'JSXElement') return;
    const inner = surface(node);
    if (!inner && !painted(node)) return;
    const elements = [...parents].reverse().filter(p => p.type === 'JSXElement');
    let outer;
    let outerElement;
    for (const parent of elements) {
      if (boundaries.has(resolve(parent.openingElement.name))) break;
      const name = surface(parent);
      if (name) { outer = name; outerElement = parent; break; }
      if (painted(parent)) { outer = 'painted wrapper'; outerElement = parent; break; }
    }
    if (!outer) return;
    // Direct RowGroup nesting is already reported by ui_patterns.
    if (outer === 'RowGroup' && groups.has(inner) && resolve(elements[0]?.openingElement.name) === 'RowGroup' && elements[0]?.children?.includes(node)) return;
    // Artwork, copyable values, controls, alerts, floating content and
    // conditionally framed shells require context. Keep these out of CI.
    const blocking = inner && certainSection(node) && certainSection(outerElement) && !documented(node) && !documented(outerElement);
    const reason = blocking
      ? 'Remove the nested ' + inner + ' section inside ' + outer + ' or make the inner content bare.'
      : 'Review the ' + (inner || 'painted panel') + ' inside ' + outer + ' against the nesting exceptions.';
    const finding = { id: 'group', reason, line: node.loc.start.line, key: 'surface-nesting' + fingerprint(node) };
    (blocking ? findings : advisories).push(finding);
  });
  return { findings, advisories };
}

export function surfaceFindings(program, file, fingerprint) {
  return scanSurfaces(program, file, fingerprint).findings;
}

export function surfaceAdvisories(program, file, fingerprint) {
  return scanSurfaces(program, file, fingerprint).advisories;
}
