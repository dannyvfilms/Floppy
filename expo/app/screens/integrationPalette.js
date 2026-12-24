import { palette, radius } from '../theme';

// Theme-token palettes for the integration screens. The shared provider,
// connection and review views read these keys; everything comes from the theme
// so light, dark and custom themes apply without hardcoded colors.
export function integrationPalette() {
  return {
    ...palette,
    background: palette.surface,
    // The colour behind the sections, for edge fades drawn on the page.
    page: palette.background,
    radius: radius.md,
    focusStyle: {},
    card: palette.surface,
    cardHovered: palette.surfaceStrong,
    cardPressed: palette.surfaceStrong,
    badgeBorder: palette.border,
    badgeBackground: palette.surfaceStrong,
    badgeText: palette.textSecondary,
    badgeHover: palette.surfaceMuted,
    statusNeutral: palette.textMuted,
    statusSuccess: palette.success,
    statusWarning: palette.warning,
    attention: palette.warning,
    pin: palette.textMuted,
    pinActive: palette.accent,
  };
}
