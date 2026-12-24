// F-PLAT / C-ROW: the platform decides how grouped rows look. On web `variant` picks
// a layout: 'web' (default) is the compact bordered card, 'inset' the rounded list
// drawn inside sheets and dialogs. iOS only draws 'inset'; Android has its own.
// groupedVariant.web/.ios/.android.js pick the platform.
export function groupedVariantFor(platform) {
  if (platform === 'web') return variant => (variant === 'inset' ? 'inset' : 'web');
  const own = platform === 'android' ? 'android' : 'inset';
  return () => own;
}

export const groupedVariant = groupedVariantFor('web');
