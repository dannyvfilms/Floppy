import assert from 'node:assert/strict';
import test from 'node:test';

import { formatPrice, normalizePriceInput, priceInputValue } from './priceFormat.js';

const german = { symbol: '€', after: true, space: '\u00a0', decimal: ',', places: 2 };
const english = { symbol: '€', after: false, space: '', decimal: '.', places: 2 };

test('formats a stored price the way the server describes', () => {
  assert.equal(formatPrice('9.99', german), '9,99\u00a0€');
  assert.equal(formatPrice('9.99', english), '€9.99');
  assert.equal(formatPrice('', german), '');
  assert.equal(formatPrice('9.99', undefined), '9.99');
});

test('prefills the price field with the viewer decimal separator', () => {
  assert.equal(priceInputValue('9.99', german), '9,99');
  assert.equal(priceInputValue(null, german), '');
});

test('reads a typed decimal comma and leaves anything ambiguous alone', () => {
  assert.equal(normalizePriceInput('9,99'), '9.99');
  assert.equal(normalizePriceInput('1.299,00'), '1299.00');
  assert.equal(normalizePriceInput('9.99'), '9.99');
  assert.equal(normalizePriceInput('1,000'), '1,000');
  assert.equal(normalizePriceInput('abc'), 'abc');
});
