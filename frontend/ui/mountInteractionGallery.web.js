// Draws one family's live examples inside the dashboard's isolated frame. The
// dashboard sends the family and theme, and gets the drawn height back.
import { createElement } from 'react';
import providerLogoSource from '../../src/static/img/netflix-logo.png';
import { mountRoot } from '../settings/root';
import { readThemePalette } from '../providers/transport.web';
import { setIconRenderer } from './Icon';
import { Icon } from './IconRenderer.web.jsx';
import { galleryFamilies, InteractionGallery } from './InteractionGallery';
import { MarkdownPreview } from './MarkdownPreview';

setIconRenderer((spec, options) => createElement(Icon, { spec, ...options }));
const host = document.getElementById('gallery');
let unmount;
window.galleryFamilies = galleryFamilies;
window.showFamily = (family, theme, initialOpen = false) => {
  unmount?.();
  document.documentElement.className = theme;
  unmount = mountRoot(host, createElement(InteractionGallery, {
    family, palette: readThemePalette(), Preview: MarkdownPreview, initialOpen, providerLogoSource,
  }));
};
new ResizeObserver(() => parent.galleryHeight?.(host.scrollHeight)).observe(host);
parent.galleryReady?.();
