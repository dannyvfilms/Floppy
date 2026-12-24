// Limits for the web sidebar's width. base.html repeats the key and limits before first paint.
export const SIDEBAR_WIDTH = { key: 'floppy:sidebar-width', min: 208, max: 400, standard: 256, step: 16 };

export function clampSidebarWidth(value) {
  return Math.min(SIDEBAR_WIDTH.max, Math.max(SIDEBAR_WIDTH.min, Math.round(value)));
}
