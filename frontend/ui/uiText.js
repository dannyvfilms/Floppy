// Django installs these functions before the web islands load. Native clients
// and standalone previews keep their supplied labels or the English defaults.
export function uiText(message) {
  return typeof gettext === 'function' ? gettext(message) : message;
}

export function uiLabels(defaults) {
  const localize = value => {
    if (typeof value === 'string') return uiText(value);
    if (Array.isArray(value)) return value.map(localize);
    if (value && Object.getPrototypeOf(value) === Object.prototype) return uiLabels(value);
    return value;
  };
  return Object.fromEntries(Object.entries(defaults).map(([key, value]) => [key, localize(value)]));
}

export function uiCount(one, many, count, context) {
  let format = count === 1 ? one : many;
  if (context && typeof npgettext === 'function') format = npgettext(context, one, many, count);
  else if (typeof ngettext === 'function') format = ngettext(one, many, count);
  return format.replace('%(count)s', count.toLocaleString());
}

// Interpolate only the fixed message. User-provided values are never looked up.
export function uiMessage(format, ...values) {
  return uiText(format).replace(/%\(value_(\d+)\)s/g, (_, n) => String(values[Number(n) - 1]));
}
