// Finds hand-written template buttons that choose their own corner (F-SHAPE).
import { readFile, readdir } from 'node:fs/promises';
import { join } from 'node:path';

const CONTROL = /<(button|a|label)\b((?:\{%[\s\S]*?%\}|\{\{[\s\S]*?\}\}|"[^"]*"|'[^']*'|[^<>"'])*)>/g;
const CLASS = /(?<![\w:-])class="((?:\{%[\s\S]*?%\}|[^"])*)"/;
// Theme-shaped Tailwind corners. Circles (`rounded-full`) and joined edges (`rounded-l-md`) are other shapes.
export const THEMED = /(?<![\w:-])rounded(?:-(?:md|lg|xl|2xl|3xl))?(?![\w-])/g;
// List rows, field triggers, tabs and tiles are not buttons.
const ROW = /(?<![\w-])(?:justify-between|text-left|space-x-3|border-l-2|border-b-2|items-start|flex-col)(?![\w-])/;
const PADDED = /(?<![\w-])px-[\s\S]*(?<![\w-])py-|(?<![\w-])py-[\s\S]*(?<![\w-])px-|(?<![\w-])(?:min-)?h-\d/;
// Rows and card links that the shape of their classes does not give away.
const NOT_BUTTONS = {
  'base.html': /items-center gap-3 px-4 py-2/, // sidebar "Explore" row
  'app/components/personal_media_section.html': /bg-\[var\(--color-panel\)\]/, // media card link
};

export async function templates(root, directory = 'src/templates') {
  const entries = await readdir(join(root, directory), { withFileTypes: true });
  return (await Promise.all(entries.map(entry => {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) return templates(root, path);
    return path.endsWith('.html') ? [path] : [];
  }))).flat();
}

// Returns [{ file, line, start, end, classes }] for button class lists with a themed corner.
export async function shapedButtons(root) {
  const found = [];
  for (const file of await templates(root)) {
    const source = await readFile(join(root, file), 'utf8');
    for (const match of source.matchAll(CONTROL)) {
      const [tag, element, attributes] = match;
      const classes = attributes.match(CLASS);
      if (!classes || !classes[1].match(THEMED) || ROW.test(classes[1])) continue;
      if (element !== 'button' && !PADDED.test(classes[1])) continue;
      if (NOT_BUTTONS[file.slice('src/templates/'.length)]?.test(classes[1])) continue;
      const start = match.index + tag.indexOf(classes[0]);
      found.push({ file, line: source.slice(0, match.index).split('\n').length, start, end: start + classes[0].length, classes: classes[1] });
    }
  }
  return found;
}
