import { File, Paths } from 'expo-file-system';

// One file per account so two people on a device keep their own Related
// Titles display modes, keyed by media type.
function preferencesFile(scope) {
  return new File(Paths.document, `floppy-related-title-modes-${scope || 'device'}.json`);
}

export async function readRelatedTitlePreferences(scope) {
  try {
    const file = preferencesFile(scope);
    if (!file.exists) {
      return null;
    }
    const parsed = JSON.parse(await file.text());
    return parsed && typeof parsed === 'object' ? parsed : null;
  } catch (error) {
    return null;
  }
}

export async function writeRelatedTitlePreferences(preferences, scope) {
  try {
    const file = preferencesFile(scope);
    if (!file.exists) {
      file.create({ intermediates: true });
    }
    await file.write(JSON.stringify(preferences));
  } catch (error) {
    // Storage is optional; the screen keeps working without it.
  }
}
