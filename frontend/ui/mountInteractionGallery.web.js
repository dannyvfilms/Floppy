// The scanned revision only supplies data. Bundle the checkout's production modules.
import { createElement } from 'react';
import { mountRoot } from '../settings/root';
import { readThemePalette } from '../providers/transport.web';
import { InteractionExplorer } from './InteractionGallery';
import { MarkdownPreview } from './MarkdownPreview';

const host = document.getElementById('gallery');
const palette = readThemePalette();
let unmount;
window.showInventory = report => {
  unmount?.();
  unmount = mountRoot(host, createElement(InteractionExplorer, { report, palette, Preview: MarkdownPreview }));
};
window.showInventory(parent.dashboardInventory);
