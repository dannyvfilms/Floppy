// The page a stack screen is showing, so the header search can follow it like
// the web header does (media type of the current page). Screens set it while
// mounted and clear it on unmount.
import { createContext } from 'react';

export const ShellLayoutContext = createContext(null);

// True around a search bar that floats over the page.
export const FloatingSearchContext = createContext(false);

// The step inside a page that wants the next Back (PageBack), newest last. The rail's Back, the edge
// swipe and Android's Back all go through App's `back`, which asks here first.
const backClaims = [];

export function claimBack(handler) {
  backClaims.push(handler);
  return () => { backClaims.splice(backClaims.indexOf(handler), 1); };
}

export function runClaimedBack() {
  const handler = backClaims[backClaims.length - 1];
  handler?.();
  return Boolean(handler);
}

let current = null;
const listeners = new Set();

export function setShellPageType(mediaType) {
  const next = mediaType || null;
  if (next === current) return;
  current = next;
  listeners.forEach(listener => listener(current));
}

export function getShellPageType() {
  return current;
}

export function subscribeShellPageType(listener) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}
