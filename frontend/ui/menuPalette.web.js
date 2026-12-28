import { rootStyle } from './rootStyle.web';

// The surface palette the shared header dropdown takes, from the page's theme tokens.
export function readMenuPalette() {
  const css = rootStyle();
  const color = (name, fallback) => css.getPropertyValue(name).trim() || fallback;
  return {
    surface: color('--color-surface', '#27272a'),
    surfaceStrong: color('--color-surface-strong', '#3f3f46'),
    surfaceMuted: color('--color-surface-muted', '#52525b'),
    background: color('--color-background', '#18181b'),
    border: color('--color-surface-border', '#3f3f46'),
    text: color('--color-text', '#fafafa'),
    textMuted: color('--color-text-muted', '#a1a1aa'),
    accent: color('--color-accent', '#6366f1'),
    accentStrong: color('--color-accent-strong', '#4f46e5'),
    accentContrast: '#ffffff',
    link: color('--color-link', '#818cf8'),
    danger: color('--color-danger', '#f87171'),
    overlay: 'rgba(0, 0, 0, 0.5)',
    radius: 12,
    radiusSmall: 8,
  };
}
