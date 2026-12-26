import { useCallback, useEffect, useRef, useState } from 'react';

// Filter state for the search page, shared by web and Expo. The server builds the
// options and the current values (`app.search_filters.filter_bar`); these helpers
// apply a FilterBar choice to them and turn them back into a query string.

// The media types whose search can be filtered, and so opened with nothing typed.
export const SEARCH_FILTER_TYPES = ['movie', 'tv'];

const emptyFields = { people: [], genre: '', releaseYear: '', certification: '', adultMode: 'default' };

// Only choices go in the URL; the server owns the defaults.
export function searchFilterParams(bar) {
  if (!bar) return {};
  const { filters, options } = bar;
  const fields = { ...emptyFields, ...filters.fields };
  const params = {};
  if (fields.people.length) params.people = fields.people.join(',');
  if (fields.people.length > 1 && filters.modes?.people === 'or') params.people_mode = 'or';
  if (fields.genre) params.genre = fields.genre;
  if (fields.releaseYear) params.year = fields.releaseYear;
  if (fields.certification) params.certification = fields.certification;
  if (fields.adultMode !== 'default') params.adult_mode = fields.adultMode;
  if (filters.statuses?.length) params.status = filters.statuses.join(',');
  // The server lists the default sort first.
  if (filters.sort && filters.sort !== options?.sorts?.[0]?.value) params.sort = filters.sort;
  if (filters.direction === 'asc') params.direction = 'asc';
  return params;
}

// Apply one FilterBar intent and return the next `{ filters, options }`.
export function applySearchFilter(bar, intent) {
  const { filters } = bar;
  const withFilters = next => ({ ...bar, filters: { ...filters, ...next } });
  const withField = (key, value) => withFilters({ fields: { ...filters.fields, [key]: value } });
  switch (intent.type) {
    case 'clear':
      return withFilters({ statuses: [], fields: emptyFields, modes: { people: 'and' } });
    case 'set':
      // A new sort starts the way people expect: A to Z, or the most popular and newest first.
      return withFilters(intent.key === 'sort'
        ? { sort: intent.value, direction: intent.value === 'title' ? 'asc' : 'desc' }
        : { [intent.key]: intent.value });
    case 'toggle': {
      const chosen = filters[intent.key] || [];
      return withFilters({ [intent.key]: chosen.includes(intent.value)
        ? chosen.filter(value => value !== intent.value) : [...chosen, intent.value] });
    }
    case 'field':
      return withField(intent.key, intent.value);
    case 'clearField':
      return withField(intent.key, emptyFields[intent.key]);
    case 'fieldMode':
      return withFilters({ modes: { ...filters.modes, [intent.key]: intent.value } });
    case 'toggleField': {
      const chosen = filters.fields[intent.key] || [];
      const next = withField(intent.key, chosen.includes(intent.value)
        ? chosen.filter(value => value !== intent.value) : [...chosen, intent.value]);
      if (!intent.option) return next;
      // A looked-up person is not in the options yet, so keep the name to show.
      return { ...next, options: { ...bar.options, sections: bar.options.sections.map(section => (
        section.key === intent.key && !section.options.some(option => option.value === intent.value)
          ? { ...section, options: [...section.options, intent.option] } : section)) } };
    }
    default:
      return bar;
  }
}

/**
 * The bar to draw and its change handler. A choice shows at once; `onParams` loads the
 * results for it, and the server's answer (`serverBar`) then replaces the local state.
 */
export function useSearchFilterBar(serverBar, onParams) {
  const [bar, setBar] = useState(serverBar);
  const latest = useRef(serverBar);
  useEffect(() => { latest.current = serverBar; setBar(serverBar); }, [serverBar]);
  const change = useCallback(intent => {
    const next = applySearchFilter(latest.current, intent);
    if (next === latest.current) return;
    latest.current = next;
    setBar(next);
    onParams(searchFilterParams(next));
  }, [onParams]);
  return [bar, change];
}

// People found by name, as FilterBar options.
export function personOptions(payload) {
  return (payload?.people || []).map(person => ({
    value: String(person.person_id), label: person.name, detail: person.known_for?.[0] || '',
  }));
}
