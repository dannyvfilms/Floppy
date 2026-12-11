const storageKey = scope => `floppy:related-title-modes:v1:${scope || 'device'}`;

export async function readRelatedTitlePreferences(scope) {
  try {
    const stored = localStorage.getItem(storageKey(scope));
    if (!stored) {
      return null;
    }
    const parsed = JSON.parse(stored);
    return parsed && typeof parsed === 'object' ? parsed : null;
  } catch (error) {
    return null;
  }
}

export async function writeRelatedTitlePreferences(preferences, scope) {
  try {
    localStorage.setItem(storageKey(scope), JSON.stringify(preferences));
  } catch (error) {
    // Storage is optional; the screen keeps working without it.
  }
}
