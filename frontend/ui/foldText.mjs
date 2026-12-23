// Matching that ignores capitals and accents, so "ultima" finds "Última".
// The same rule as `fold_text` in src/app/text_search.py and src/static/js/fold-text.js.
export function foldText(value) {
  return String(value ?? '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
}

/** Whether `value` contains what was typed. An empty query matches everything. */
export function matchesText(value, query) {
  return foldText(value).includes(foldText(query).trim());
}
