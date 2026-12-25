// The only writable mounts are replica assets, never the checkout.
import { watch, writeFileSync, renameSync } from 'node:fs';
import { execFileSync } from 'node:child_process';

let timer;
let ui = true;
let css = true;
let python = false;

function rebuild() {
  try {
    if (ui) execFileSync('node', ['scripts/build_ui.mjs'], { stdio: 'inherit' });
    if (css) execFileSync('node_modules/.bin/tailwindcss',
      ['-i', 'src/static/css/input.css', '-o', '/assets/main.css'], { stdio: 'inherit' });
    writeFileSync('/assets/next', JSON.stringify({ id: Date.now(), python }));
    renameSync('/assets/next', '/assets/version');
    ui = css = python = false;
    console.log('Assets ready', new Date().toISOString());
  } catch (error) {
    console.error(error.message);
  }
}

for (const dir of ['frontend', 'src', 'scripts']) {
  watch(dir, { recursive: true }, (_, file) => {
    if (!file || /(^|\/)(db|logs|backups|__pycache__|static\/ui)(\/|$)/.test(file)) return;
    ui ||= dir === 'frontend' || dir === 'scripts';
    css ||= dir === 'src' && /\.(html|css|js|py)$/.test(file);
    python ||= file.endsWith('.py');
    clearTimeout(timer);
    timer = setTimeout(rebuild, 250);
  });
}
rebuild();
