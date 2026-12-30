// Translations the web page hands over, keyed by the English text. Native sets
// none yet, so every lookup falls back to English.
let table = {};

export function setSettingsCopy(next) {
  table = next || {};
}

export function t(text, values = {}) {
  return Object.entries(values).reduce(
    (result, [name, value]) => result.replaceAll(`{${name}}`, String(value)), table[text] || text);
}

export function translated(labels) {
  return Object.fromEntries(Object.entries(labels).map(([key, value]) => [key, t(value)]));
}
