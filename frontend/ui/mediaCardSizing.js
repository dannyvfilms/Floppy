// Width used by the Lists page's responsive media-card grid.
export function mediaCardGridWidth(viewportWidth, available = viewportWidth - 32) {
  const columns = viewportWidth >= 760 ? 4 : viewportWidth >= 560 ? 3 : 2;
  return Math.min(184, Math.max(128, (available - (columns - 1) * 12) / columns));
}

// Home's compact shelf cards, and the smallest card the app draws.
export const COMPACT_CARD_WIDTH = 110;

// Home playback spans the same number of regular cards as the user's mobile
// grid preference, or two cards on desktop. Compact phone cards use the Home
// shelf's shared 110 pt width.
export function playbackCardWidth(viewportWidth, mobileGridLayout = 'compact') {
  if (viewportWidth >= 769) return mediaCardGridWidth(viewportWidth) * 2 + 12;

  const compact = mobileGridLayout !== 'comfortable';
  const columns = compact ? 3 : 2;
  const gap = compact ? 16 : 12;
  const cardCap = compact ? 110 : 168;
  const width = Math.min(cardCap, (viewportWidth - 32 - (columns - 1) * gap) / columns);
  return width * columns + (columns - 1) * gap;
}

// Match .media-grid in input.css. Phones fill the row, wider mobile screens
// add cards at the cap. Measured containers already exclude padding and rails.
export function libraryGridLayout(viewportWidth, mobileGridLayout = 'compact', available = viewportWidth - 32) {
  const gap = 12;
  // Size breakpoints against the pane, even when a sidebar narrows it
  // without changing the window. The measured width already excludes gutters.
  const pane = Math.min(viewportWidth, available + 32);
  if (viewportWidth >= 769 && available >= 600) {
    return { width: Math.floor(mediaCardGridWidth(viewportWidth, available)), gap };
  }

  const compact = mobileGridLayout !== 'comfortable';
  const columns = compact ? 3 : 2;
  const cap = pane <= 480 ? Infinity : compact ? 108 : 168;
  // Fractional column widths can round up in Yoga and wrap the final card.
  const width = Math.floor((available - (columns - 1) * gap) / columns);
  return { width: Math.max(1, Math.min(cap, width)), gap };
}
