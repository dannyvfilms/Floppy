import { useRef } from 'react';
import { usePoller } from '../../../frontend/ui/usePoller';
import { getActiveAuthSession } from './authSession';
import { createChangeCheck } from './libraryChangesCore.mjs';

const CHECK_MS = 15000;

/**
 * Calls onChange when the user's tracking changed somewhere else (a scrobble,
 * the API, another device) while this screen is open. One small request every
 * 15 seconds; the screen reloads only after a real change. onChange may return
 * false to be asked again next time, for example while a save is running.
 */
export function useLibraryChanges(onChange, { enabled = true, restartKey = '' } = {}) {
  const latest = useRef(onChange);
  latest.current = onChange;
  const check = useRef(null);
  const checkKey = useRef(null);
  const session = getActiveAuthSession();
  if (checkKey.current !== restartKey || !check.current) {
    checkKey.current = restartKey;
    check.current = createChangeCheck({
      request: path => getActiveAuthSession().request(path),
      onChange: () => latest.current(),
    });
  }
  usePoller(check.current, {
    enabled: enabled && typeof session?.request === 'function',
    restartKey, intervalMs: CHECK_MS, firstDelayMs: 0,
  });
}
