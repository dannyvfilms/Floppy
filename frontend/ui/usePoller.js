import { useEffect, useRef } from 'react';
import { useScreenFocused } from './screenFocus';
import { createPoller } from './poller.mjs';
import { pollEnvironment } from './pollEnvironment';

/**
 * Checks for updates while `enabled`. `run` may change between renders without
 * restarting the timer; change `restartKey` to start over (a new item, a new
 * job). `run` receives { isCurrent } so a late answer can be dropped.
 * Options are those of createPoller. Returns a ref whose current value has
 * checkNow().
 */
export function usePoller(run, { enabled: wanted = true, restartKey = '', intervalMs, ...options }) {
  // A screen kept under another one stops checking until it is back in view.
  const enabled = useScreenFocused() && wanted;
  const latest = useRef(null);
  latest.current = { run, onLimit: options.onLimit };
  const poller = useRef(null);
  const { firstDelayMs, maxChecks, background } = options;
  useEffect(() => {
    if (!enabled) return undefined;
    let current = true;
    const isCurrent = () => current;
    poller.current = createPoller({
      run: () => latest.current.run({ isCurrent }),
      onLimit: () => latest.current.onLimit?.(),
      intervalMs, firstDelayMs, maxChecks, background,
      environment: pollEnvironment,
    });
    return () => {
      current = false;
      poller.current?.stop();
      poller.current = null;
    };
  // firstDelayMs only matters at the start. A caller may change it after the first
  // check, and restarting then would throw away the answer on its way.
  }, [enabled, restartKey, intervalMs, maxChecks, background]);
  return poller;
}
