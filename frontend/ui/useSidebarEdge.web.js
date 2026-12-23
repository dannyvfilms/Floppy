import { useEffect, useRef, useState } from 'react';
import { SIDEBAR_WIDTH, clampSidebarWidth } from './sidebarWidth.mjs';

// Web only: drag the sidebar's edge to change its width. Native has no dragged edge: phones use
// the tab bar and iPad and Android tablets draw the system's own sidebar, which sets its width.
//
// The width is a CSS variable on <html>, so the page beside the sidebar and the toasts follow it,
// and base.html sets it again before the first paint. It is kept per browser, not per account,
// because the right width depends on the screen.

function store(width) {
  try {
    if (width === SIDEBAR_WIDTH.standard) localStorage.removeItem(SIDEBAR_WIDTH.key);
    else localStorage.setItem(SIDEBAR_WIDTH.key, String(width));
  } catch { /* storage is off: the width lasts until the page is left */ }
}

function show(width) {
  document.documentElement.style.setProperty('--sidebar-width', `${width}px`);
}

/** The sidebar's `edge` props: its width, its limits and the handlers that change it. */
export function useSidebarEdge(host, label) {
  const [width, setWidth] = useState(() => Number.parseInt(
    document.documentElement.style.getPropertyValue('--sidebar-width'), 10) || SIDEBAR_WIDTH.standard);
  const drag = useRef(null);
  const change = (value, save = true) => {
    const next = clampSidebarWidth(value);
    show(next);
    setWidth(next);
    if (save) store(next);
    return next;
  };
  // A page swap in the middle of a drag must not leave the page unselectable.
  useEffect(() => () => document.documentElement.classList.remove('sidebar-resizing'), []);

  const start = event => {
    if (event.button !== 0) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { x: event.clientX, width: host.closest('aside').getBoundingClientRect().width };
    document.documentElement.classList.add('sidebar-resizing');
  };
  const move = event => {
    if (drag.current) change(drag.current.width + event.clientX - drag.current.x, false);
  };
  const end = event => {
    if (!drag.current) return;
    if (event.clientX !== drag.current.x) change(drag.current.width + event.clientX - drag.current.x);
    drag.current = null;
    document.documentElement.classList.remove('sidebar-resizing');
  };
  const cancel = () => {
    if (!drag.current) return;
    change(drag.current.width, false);
    drag.current = null;
    document.documentElement.classList.remove('sidebar-resizing');
  };
  const key = event => {
    const target = {
      ArrowLeft: width - SIDEBAR_WIDTH.step,
      ArrowRight: width + SIDEBAR_WIDTH.step,
      Home: SIDEBAR_WIDTH.min,
      End: SIDEBAR_WIDTH.max,
      Enter: SIDEBAR_WIDTH.standard,
    }[event.key];
    if (target == null) return;
    event.preventDefault();
    change(target);
  };

  return { label, min: SIDEBAR_WIDTH.min, max: SIDEBAR_WIDTH.max, width,
    handlers: { onPointerDown: start, onPointerMove: move, onPointerUp: end, onPointerCancel: cancel,
      // React Native Web's View drops onDoubleClick, so the second click of a pair resets the width.
      onClick: event => { if (event.detail === 2) change(SIDEBAR_WIDTH.standard); }, onKeyDown: key } };
}
