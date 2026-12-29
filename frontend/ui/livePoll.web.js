import { uiText } from './uiText.js';
import { createPoller } from './poller.mjs';
import { pollEnvironment } from './pollEnvironment.web.js';

// Lets a Django template poll with the shared rules instead of htmx's
// "every 15s", which overlaps, never backs off and runs in hidden tabs:
//
//   <div hx-get="…" hx-trigger="live-poll" data-live-poll="15"></div>
//
// data-live-first="1"       seconds before the first check
// data-live-skip="selector" skip a round while this matches (an open panel)
// data-live-background      keep checking in a hidden tab
//
// A view decorated with app.live_updates.live_poll gives out a change stamp;
// it is sent back here so an unchanged page costs the server almost nothing.
const STAMP = 'X-Live-Stamp';
const ANSWER_TIMEOUT_MS = 60000;
const pollers = new WeakMap();
const stamps = new WeakMap();
const waiting = new Map();

function failure(xhr) {
  const seconds = Number(xhr?.getResponseHeader?.('Retry-After'));
  return Object.assign(new Error(uiText('Live check failed')), {
    retryAfterMs: Number.isFinite(seconds) ? seconds * 1000 : 0,
  });
}

function check(element) {
  // Swapped out or navigated away: the replacement starts its own timer.
  if (!element.isConnected) return false;
  const { liveSkip } = element.dataset;
  if (liveSkip && document.querySelector(liveSkip)) return true;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => finish(reject, failure()), ANSWER_TIMEOUT_MS);
    function finish(settle, value) {
      clearTimeout(timer);
      waiting.delete(element);
      settle(value);
    }
    waiting.set(element, detail => {
      const { xhr, successful } = detail;
      if (!successful) finish(reject, failure(xhr));
      else {
        const stamp = xhr.getResponseHeader(STAMP);
        if (stamp) stamps.set(element, stamp);
        // 286 is htmx's "stop polling" answer.
        finish(resolve, xhr.status !== 286);
      }
    });
    window.htmx.trigger(element, 'live-poll');
  });
}

function start(element) {
  const seconds = Number(element?.dataset?.livePoll);
  if (!seconds || pollers.has(element)) return;
  const first = Number(element.dataset.liveFirst);
  pollers.set(element, createPoller({
    run: () => check(element),
    intervalMs: seconds * 1000,
    firstDelayMs: (first || seconds) * 1000,
    background: 'liveBackground' in element.dataset,
    environment: pollEnvironment,
  }));
}

export function installLivePolls() {
  document.addEventListener('htmx:afterProcessNode', event => start(event.detail.elt));
  document.addEventListener('htmx:beforeCleanupElement', event => {
    pollers.get(event.detail.elt)?.stop();
  });
  document.addEventListener('htmx:configRequest', event => {
    const stamp = stamps.get(event.detail.elt);
    if (stamp) event.detail.headers[STAMP] = stamp;
  });
  document.addEventListener('htmx:afterRequest', event => {
    const { elt, xhr } = event.detail;
    // A page's own first load can already say there is nothing to wait for.
    if (xhr?.status === 286) pollers.get(elt)?.stop();
    waiting.get(elt)?.(event.detail);
  });
  const scan = () => document.querySelectorAll('[data-live-poll]').forEach(start);
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', scan);
  else scan();
}
