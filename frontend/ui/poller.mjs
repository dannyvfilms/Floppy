// The one timer behind every "check again in a while" in Floppy: Django pages
// (livePoll.web.js), React pages and the phone app (usePoller.js). It has no
// browser or React Native calls, so the rules are the same everywhere:
// one check at a time, nothing while the page is hidden or offline, a check on
// return, and longer waits when the server is slow or failing.
// Contract: docs/architecture/live-updates.md.
export const MAX_BACKOFF_MS = 5 * 60 * 1000;
// A slow server still answers, so its checks spread out less than failed ones.
const SLOW_FACTOR = 3;
// Flicking between tabs must not send a check each time.
const RETURN_GRACE_MS = 2000;

/**
 * @param run checks once. Return false to stop; throw to retry later
 *   (error.retryAfterMs is honoured).
 * @param intervalMs wait between checks.
 * @param firstDelayMs wait before the first check (default intervalMs).
 * @param maxChecks stop after this many, calling onLimit.
 * @param background keep checking while hidden (a sign-in finishing elsewhere).
 * @param environment { isActive(), subscribe(listener) -> unsubscribe }.
 */
export function createPoller({
  run, intervalMs, firstDelayMs = intervalMs, maxChecks = Infinity, onLimit,
  background = false, environment, now = Date.now,
  setTimer = (fn, ms) => setTimeout(fn, ms), clearTimer = id => clearTimeout(id),
}) {
  let timer = null;
  let running = false;
  let stopped = false;
  let checks = 0;
  let waitMs = intervalMs;
  let dueAt = now() + firstDelayMs;
  let lastEnd = null;
  let wasActive = isActive();

  function isActive() {
    return background || !environment || environment.isActive();
  }

  function schedule() {
    clearTimer(timer);
    timer = null;
    if (stopped || running || !isActive()) return;
    timer = setTimer(check, Math.max(0, dueAt - now()));
  }

  async function check() {
    timer = null;
    if (stopped || running || !isActive()) return;
    if (checks >= maxChecks) {
      stop();
      onLimit?.();
      return;
    }
    running = true;
    checks += 1;
    const started = now();
    let retryAfterMs = 0;
    let failed = false;
    try {
      if (await run() === false) stop();
    } catch (error) {
      failed = true;
      retryAfterMs = Number(error?.retryAfterMs) || 0;
    }
    running = false;
    if (stopped) return;
    lastEnd = now();
    const slow = lastEnd - started >= intervalMs;
    if (failed) waitMs = Math.max(retryAfterMs, Math.min(Math.max(MAX_BACKOFF_MS, intervalMs), waitMs * 2));
    else if (slow) waitMs = Math.min(intervalMs * SLOW_FACTOR, waitMs * 2);
    else waitMs = intervalMs;
    dueAt = lastEnd + waitMs;
    schedule();
  }

  const unsubscribe = environment?.subscribe?.(() => {
    const active = isActive();
    if (active && !wasActive && (lastEnd === null || now() - lastEnd >= RETURN_GRACE_MS)) {
      dueAt = lastEnd === null ? dueAt : now();
    }
    wasActive = active;
    schedule();
  });

  function stop() {
    stopped = true;
    clearTimer(timer);
    timer = null;
    unsubscribe?.();
  }

  schedule();
  return {
    stop,
    /** Check now, for example right after the person did something. */
    checkNow() { dueAt = now(); schedule(); },
  };
}
