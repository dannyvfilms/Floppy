// The colours of every button tone (C-ACTION.2), for the shared native Button. Screens name a tone and never a
// colour. The app registers its theme once, so a theme or a custom palette recolours every button; the web draws
// the same tones from the theme's CSS variables in controls.css.
const defaultTheme = {
  action: '#4f46e5', actionPressed: '#4338ca', onAction: '#ffffff',
  surfaceStrong: '#39404b', surfaceMuted: '#3e454d', surfaceBorder: '#454d59', border: '#2c3136',
  text: '#f3f4f6', textSecondary: '#d1d5db', link: '#a5b4fc', dangerText: '#fca5a5',
  buttonRadius: 6,
};

let readTheme = () => defaultTheme;

export function setButtonTheme(read) {
  readTheme = read;
}

export const buttonRadius = () => readTheme().buttonRadius ?? defaultTheme.buttonRadius;

const clear = 'transparent';
const dangerWash = 'rgba(220, 38, 38, 0.2)';

// Red fills stay the same in every theme, like the web's.
const tones = {
  primary: t => ({ background: t.action, pressed: t.actionPressed, text: t.onAction, border: clear }),
  surface: t => ({ background: t.surfaceStrong, pressed: t.surfaceMuted, text: t.text, border: t.surfaceBorder }),
  ghost: t => ({ background: clear, pressed: t.surfaceStrong, text: t.textSecondary, border: t.border }),
  text: t => ({ background: clear, pressed: t.surfaceStrong, text: t.link, border: clear }),
  'text-quiet': t => ({ background: clear, pressed: t.surfaceStrong, text: t.textSecondary, border: clear }),
  'danger-solid': () => ({ background: '#dc2626', pressed: '#b91c1c', text: '#ffffff', border: clear }),
  'danger-deep': () => ({ background: '#b91c1c', pressed: '#991b1b', text: '#ffffff', border: clear }),
  'ghost-danger': t => ({ background: clear, pressed: dangerWash, text: t.dangerText, border: clear }),
};

export const BUTTON_TONES = Object.keys(tones);

export function buttonTone(tone) {
  return (tones[tone] || tones.primary)(readTheme());
}

// A chosen value that opens its editor, such as a date in a row: the platform's chip grey, or the theme's own, no edge.
export function buttonChip(fill) {
  const theme = readTheme();
  return { background: fill || theme.surfaceStrong, pressed: theme.surfaceStrong, text: theme.text, border: clear };
}
