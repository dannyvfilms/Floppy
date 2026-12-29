import { theme } from './theme';
import { darkTokens } from './themeTokens';

// Names a component uses for a theme colour.
const aliases = {
  badgeBackground: 'surfaceStrong', badgeText: 'textSecondary', badgeBorder: 'surfaceBorder', badgeHover: 'surfaceHover',
  card: 'surface', cardHovered: 'surfaceStrong', cardPressed: 'surfaceStrong', pageBackground: 'background',
  muted: 'textMuted', disabled: 'textMuted', pin: 'textMuted', pinActive: 'link', focus: 'accent',
  placeholder: 'surfaceStrong', unlit: 'surfaceBorder',
  statusNeutral: 'textMuted', statusSuccess: 'success', statusWarning: 'warning',
};

/** A component's default palette: the theme colours it names, read when it draws, plus anything that is its own.
 * 'background:surfaceStrong' gives a theme colour the component's own name. */
export function themePalette(names, own = {}) {
  const palette = {};
  // The label matches the fill it sits on: a component that fills with the theme's accent gets the accent's own text
  // colour, which is dark on a pale accent such as Nord's.
  const accentText = names.includes('accentStrong:accent') ? 'accentContrast' : 'onAccentStrong';
  names.forEach(entry => {
    const [name, token = name === 'accentText' ? accentText : aliases[name] || name] = entry.split(':');
    if (!(token in theme)) throw new Error(`Unknown theme colour: ${name}`);
    Object.defineProperty(palette, name, { enumerable: true, configurable: true, get: () => theme[token] });
  });
  return Object.defineProperties(palette, Object.getOwnPropertyDescriptors(own));
}

/** Text over darkened artwork: the dark theme's text in every theme, because the artwork behind it stays dark. */
export const onArtwork = { text: darkTokens.text, textSecondary: darkTokens.textSecondary, textMuted: darkTokens.textSecondary };
