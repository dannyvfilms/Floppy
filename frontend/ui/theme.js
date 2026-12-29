import { createTheme, darkTokens } from './themeTokens';

// The shared components' colours in the apps. The app registers its theme here (expo/app/theme.js); until then, as in a
// test, the built-in dark theme answers. theme.web.js is the web's twin.
export const navigationButton = { hoverDim: 'rgba(255, 255, 255, 0.05)' };

const source = createTheme({
  ...darkTokens,
  surfaceHover: '#454d5a', fieldBorder: '#4b5563', accentSoft: 'rgba(74, 158, 255, 0.15)',
  accentStrong: '#4f46e5', onAccentStrong: '#ffffff',
  danger: '#ef4444', success: '#10b981', warning: '#f59e0b', star: '#facc15', overlay: 'rgba(0, 0, 0, 0.55)',
});

export const theme = source.theme;
export const setTheme = source.setTheme;
