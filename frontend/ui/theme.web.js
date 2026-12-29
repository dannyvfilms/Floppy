import { createTheme } from './themeTokens';

// The shared components' colours on the web: the page theme's CSS variables, so every theme and custom palette applies.
// The Expo web app registers its own theme over them, as the native apps do (theme.js).
const color = name => `var(--color-${name})`;

export const navigationButton = {
  hoverDim: color('hover-dim'), radius: 'var(--theme-radius, 6px)',
  focus: { outlineStyle: 'solid', outlineWidth: 2, outlineColor: color('accent'), outlineOffset: 2 },
};

const source = createTheme({
  background: color('page-bg'), sidebar: color('sidebar'), panel: color('panel'),
  surface: color('surface'), surfaceStrong: color('surface-strong'), surfaceMuted: color('surface-muted'),
  surfaceHover: color('surface-hover'), surfaceDim: color('surface-dim'),
  border: color('surface-border'), surfaceBorder: color('surface-border'), fieldBorder: 'var(--color-gray-600, #4b5563)',
  text: color('text'), textSecondary: color('text-secondary'), textMuted: color('text-muted'), link: color('link'),
  accent: color('accent'), accentContrast: color('accent-contrast'),
  accentSoft: 'color-mix(in srgb, var(--color-accent) 15%, transparent)',
  accentStrong: 'var(--button-action)', onAccentStrong: 'var(--button-on-action)',
  danger: color('error-text'), dangerText: color('error-text'), success: color('status-clean'), warning: color('warning-text'),
  star: '#facc15', overlay: 'rgba(0, 0, 0, 0.55)',
});

export const theme = source.theme;
export const setTheme = source.setTheme;
