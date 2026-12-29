// Which History entries share one recycled block, and when a block may be
// emptied. Pure logic for the recycled rows in HistoryFeed.

// Rows of cards (or list rows) in one block.
export const ROWS_PER_BLOCK = 6;

// How many cards of `itemWidth` sit side by side in `width`. A list passes no
// item width: one entry per row.
export function itemsPerRow(width, itemWidth, gap = 0) {
  if (!(width > 0) || !(itemWidth > 0)) return 1;
  return Math.max(1, Math.floor((width + gap) / (itemWidth + gap)));
}

// Blocks always break between rows, so splitting never changes where a card sits.
export function recycledBlocks(items, perRow = 1, rows = ROWS_PER_BLOCK) {
  const size = Math.max(1, perRow * rows);
  const blocks = [];
  for (let start = 0; start < items.length; start += size) blocks.push(items.slice(start, start + size));
  return blocks;
}

// Identifies what a measured height belongs to: new entries draw the block again
// before it can be emptied.
export function blockSignature(entries) {
  return entries.map(entry => entry.key).join(',');
}

// A block is emptied only when it is far from the screen and its current
// contents have been measured, so the blank space left behind is exact.
export function blockCollapsed(level, measured, signature) {
  return level === 'far' && measured?.signature === signature && measured.height > 0;
}
