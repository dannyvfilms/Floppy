// Whether the viewer's built-in star scale takes tenths. A small store, because
// every star row needs it and none of their models carry preferences. Native:
// filled from the server preferences (useRatingPrecisionSync, Ratings page).
import { useSyncExternalStore } from 'react';

let decimals = false;
const listeners = new Set();
const subscribe = listener => {
  listeners.add(listener);
  return () => listeners.delete(listener);
};
const read = () => decimals;

export function setRatingDecimals(value) {
  if (Boolean(value) === decimals) return;
  decimals = Boolean(value);
  listeners.forEach(listener => listener());
}

export const useRatingDecimals = () => useSyncExternalStore(subscribe, read, read);
