import { theme } from './theme';

// Names a component uses for a theme colour.
const aliases = {
  badgeBackground: 'surfaceStrong', badgeText: 'textSecondary', badgeBorder: 'surfaceBorder', badgeHover: 'surfaceHover',
  card: 'surface', cardHovered: 'surfaceStrong', cardPressed: 'surfaceStrong', pageBackground: 'background',
  muted: 'textMuted', disabled: 'textMuted', pin: 'textMuted', pinActive: 'link', focus: 'accent',
  accentText: 'onAccentStrong', placeholder: 'surfaceStrong', unlit: 'surfaceBorder',
  statusNeutral: 'textMuted', statusSuccess: 'success', statusWarning: 'warning',
};

/** A component's default palette: the theme colours it names, read when it draws, plus anything that is its own.
 * 'background:surfaceStrong' gives a theme colour the component's own name. */
export function themePalette(names, own = {}) {
  const palette = {};
  names.forEach(entry => {
    const [name, token = aliases[name] || name] = entry.split(':');
    if (!(token in theme)) throw new Error(`Unknown theme colour: ${name}`);
    Object.defineProperty(palette, name, { enumerable: true, configurable: true, get: () => theme[token] });
  });
  return Object.defineProperties(palette, Object.getOwnPropertyDescriptors(own));
}
