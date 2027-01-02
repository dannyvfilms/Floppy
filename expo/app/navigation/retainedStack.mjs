// Which screens of the in-app history stay mounted, and when one coming back
// into view has to read the server again. Pure, so it is tested without React.

// Stack screens kept above the tab's root. Older ones are rebuilt on return.
export const RETAINED_DEPTH = 3;
// A retained screen hidden longer than this reads again, silently, on return.
export const FRESH_MS = 60000;

export function retainedLayers(rootKey, stack, depth = RETAINED_DEPTH) {
  const layers = [{ key: rootKey, entry: null }, ...stack.map(entry => ({ key: `entry:${entry.id}`, entry }))];
  const kept = layers.length - 1 > depth ? [layers[0], ...layers.slice(-depth)] : layers;
  return kept.map((layer, index) => ({ ...layer, focused: index === kept.length - 1 }));
}

/**
 * What to do with a screen that was hidden and is in view again:
 * 'keep' it as it is, 'revalidate' it in place, or 'rebuild' it. A screen that
 * cannot revalidate is rebuilt only after a write, which is what it did on
 * every return before screens were retained.
 */
export function returnAction({ hidden, now, writes, canRevalidate }) {
  const wrote = writes !== hidden.writes;
  if (canRevalidate) return wrote || now - hidden.at > FRESH_MS ? 'revalidate' : 'keep';
  return wrote ? 'rebuild' : 'keep';
}
