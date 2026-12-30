// The built-in dark theme's colours, for the apps' theme (expo/app/themeState.js) and the shared components alike.
export const darkTokens = {
  background: '#212529',
  // The side menu's own colour: --color-sidebar on the web.
  sidebar: '#1a1d20',
  surface: '#2a2f35',
  surfaceStrong: '#39404b',
  surfaceDim: '#262a2f',
  panel: '#272c31',
  surfaceMuted: '#3e454d',
  border: '#2c3136',
  surfaceBorder: '#454d59',
  text: '#f3f4f6',
  textSecondary: '#d1d5db',
  textMuted: '#adb5bd',
  accent: '#4a9eff',
  accentContrast: '#111827',
  link: '#a5b4fc',
  dangerText: '#fca5a5',
};

/** The colours shared components read. `setTheme` lets an app answer with its own; `defaults` fills any it leaves out. */
export function createTheme(defaults) {
  let readTheme = () => defaults;
  const theme = {};
  Object.keys(defaults).forEach(key => {
    Object.defineProperty(theme, key, { enumerable: true, get: () => readTheme()[key] ?? defaults[key] });
  });
  return { theme, setTheme: read => { readTheme = read; } };
}
