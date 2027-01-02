// Discover Languages: the wording and the picker order shared by web and Expo.

export const discoverLanguageCopy = {
  mode: { label: 'Discover Languages', help: 'Which suggestions Discover shows.' },
  languages: {
    label: 'Suggestion Languages',
    help: 'Used when preferring or filtering.',
    placeholder: 'None selected',
    search: 'Search languages',
    empty: 'No languages found',
  },
};

export const discoverLanguageModes = [
  { value: 'all', label: 'All languages' },
  { value: 'prefer', label: 'Prefer selected' },
  { value: 'only', label: 'Only selected' },
];

// The browser's or device's first language, when it is in the list, then the rest
// alphabetically. The picker itself moves the selected languages above these.
// Nothing is ever selected on the user's behalf.
export function orderLanguageOptions(options, locales) {
  const preferred = String(locales?.[0] || '').split(/[-_]/)[0].toLowerCase();
  const sorted = [...(options || [])].sort((a, b) => a.label.localeCompare(b.label));
  return [...sorted.filter(option => option.value === preferred),
    ...sorted.filter(option => option.value !== preferred)];
}
