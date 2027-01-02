// Prices as the server says this viewer writes them (#2717). The server picks
// the symbol, its side and the decimal separator (users/currency.py) and sends
// them as `price_format`, so web and app show the same text.

export function formatPrice(value, style) {
  if (value == null || value === '') return '';
  const amount = Number(value);
  if (!style || !Number.isFinite(amount)) return String(value);
  const number = amount.toFixed(style.places).replace('.', style.decimal);
  const parts = style.after ? [number, style.symbol] : [style.symbol, number];
  return parts.join(style.space);
}

// The stored number as the person types it: "9.99" becomes "9,99".
export function priceInputValue(value, style) {
  if (value == null) return '';
  return style ? String(value).replace('.', style.decimal) : String(value);
}

// The copy form's fields with the price example written the viewer's way.
export function withPriceExample(fields, style) {
  return style ? fields.map(field => (field.name === 'purchasePrice'
    ? { ...field, example: priceInputValue('9.99', style) } : field)) : fields;
}

// A typed decimal comma ("9,99", "1.299,00") as a decimal point; anything else
// is returned as typed. Mirrors normalize_price_input in users/currency.py.
export function normalizePriceInput(value) {
  const text = String(value ?? '').trim();
  if (/^-?(\d+|\d{1,3}(\.\d{3})+),\d{1,2}$/.test(text)) {
    return text.replace(/\./g, '').replace(',', '.');
  }
  return value;
}
