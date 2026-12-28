// Web carve-out: the page already says which scale the viewer uses, and each
// island bundle must agree, so the value lives on <html> (see base.html).
import { useSyncExternalStore } from 'react';

const EVENT = 'floppy:rating-precision';
const read = () => typeof document !== 'undefined' && document.documentElement.dataset.ratingDecimals === 'true';
const subscribe = listener => {
  window.addEventListener(EVENT, listener);
  return () => window.removeEventListener(EVENT, listener);
};

export function setRatingDecimals(value) {
  if (typeof document === 'undefined' || Boolean(value) === read()) return;
  document.documentElement.dataset.ratingDecimals = String(Boolean(value));
  window.dispatchEvent(new Event(EVENT));
}

export const useRatingDecimals = () => useSyncExternalStore(subscribe, read, () => false);
