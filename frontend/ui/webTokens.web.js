// Theme tokens as CSS variables: React Native Web passes them through, so a browser island follows the theme
// without reading computed styles. Use a resolved palette instead when a colour has to be calculated with.
export const webTokens = {
  background: 'var(--color-surface)', text: 'var(--color-text)', textSecondary: 'var(--color-text-secondary)',
  textMuted: 'var(--color-text-muted)', surface: 'var(--color-surface)', surfaceStrong: 'var(--color-surface-strong)',
  surfaceMuted: 'var(--color-surface-hover)', surfaceHover: 'var(--color-surface-hover)', border: 'var(--color-surface-border)',
  accent: 'var(--color-accent)', accentStrong: 'var(--color-accent-strong)', link: 'var(--color-link)',
  danger: 'var(--color-danger)', accentText: '#ffffff', accentContrast: '#ffffff', overlay: 'rgba(0, 0, 0, 0.5)',
};
