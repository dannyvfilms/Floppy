import { createElement, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { DropdownInsetsContext, KeyboardOverlapContext } from '../ui/keyboardOverlapContext';
import { useKeyboardOverlap } from '../ui/keyboardOverlap.web';

// React Native Web gives every Text and TextInput its own system font stack
// (-apple-system, Segoe UI, Roboto...). The release pages inherit the Tailwind
// body stack (ui-sans-serif, system-ui...), so React text looked different on
// Windows and Linux. Point RNW's default rules at the page font; explicit
// fontFamily styles (monospace code, for example) use their own classes and win.
const INHERIT_FONT_RULES = new Set(['.css-146c3p1', '.css-11aywtz']);
const patchedFontRules = new Set();

function inheritPageFont() {
  if (patchedFontRules.size === INHERIT_FONT_RULES.size) return;
  const sheet = document.getElementById('react-native-stylesheet')?.sheet;
  if (!sheet) return;
  for (const rule of sheet.cssRules) {
    if (INHERIT_FONT_RULES.has(rule.selectorText) && !patchedFontRules.has(rule.selectorText)) {
      rule.style.fontFamily = 'inherit';
      patchedFontRules.add(rule.selectorText);
    }
  }
}

// The web's safe area is the --safe-* custom properties (input.css). Menus read it so
// they stay out of a status rail, and it changes when the device turns or folds.
function readSafeArea() {
  const style = globalThis.window?.getComputedStyle?.(document.documentElement);
  const read = side => parseFloat(style?.getPropertyValue(`--safe-${side}`)) || 0;
  return { top: read('top'), right: read('right'), bottom: read('bottom'), left: read('left') };
}

function SafeArea({ children }) {
  const [insets, setInsets] = useState(readSafeArea);
  useEffect(() => {
    const update = () => setInsets(readSafeArea());
    globalThis.window?.addEventListener?.('resize', update);
    return () => globalThis.window?.removeEventListener?.('resize', update);
  }, []);
  return createElement(DropdownInsetsContext.Provider, { value: insets }, children);
}

export function mountRoot(host, element) {
  const fallback = [...host.childNodes].map((node) => node.cloneNode(true));
  const root = createRoot(host);
  try {
    flushSync(() => root.render(createElement(KeyboardOverlapContext.Provider, { value: useKeyboardOverlap }, createElement(SafeArea, null, element))));
  } catch (error) {
    root.unmount();
    host.replaceChildren(...fallback);
    throw error;
  }
  inheritPageFont();
  host.dataset.reactMounted = 'true';
  return () => {
    root.unmount();
    host.replaceChildren(...fallback);
    delete host.dataset.reactMounted;
  };
}
