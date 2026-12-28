// Per-account Related Titles and Recommendations choices in this browser.
const storageKey = scope => `floppy:related-title-modes:v1:${scope || 'device'}`;

export function readRelatedModes(scope) {
  try {
    const parsed = JSON.parse(window.localStorage.getItem(storageKey(scope)) || 'null');
    // Expo Web stores { modes: {...} } under the same key; older web saves were the flat map.
    const modes = parsed && typeof parsed === 'object' ? (parsed.modes ?? parsed) : {};
    return modes && typeof modes === 'object' ? modes : {};
  } catch {
    return {};
  }
}

// Re-reads first: the two detail sections are separate roots writing one map.
export function writeRelatedMode(scope, key, value) {
  const modes = { ...readRelatedModes(scope), [key]: value };
  try {
    window.localStorage.setItem(storageKey(scope), JSON.stringify({ modes }));
  } catch {
    // Storage can be unavailable (private windows); the picker still works.
  }
  return modes;
}
