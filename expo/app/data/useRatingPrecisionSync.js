import { useEffect, useState } from 'react';
import { setRatingDecimals } from '../../../frontend/ui/ratingPrecision';
import { getActiveAuthSession, subscribeAuthSession } from './authSession';
import { createSettingsTransport } from './settingsTransport';

// Native only: the web page carries this on <html>. Star rows across the app read it.
export function useRatingPrecisionSync() {
  const [session, setSession] = useState(() => getActiveAuthSession());
  useEffect(() => subscribeAuthSession(setSession), []);
  useEffect(() => {
    if (!session) {
      setRatingDecimals(false);
      return undefined;
    }
    let active = true;
    createSettingsTransport({ auth: session }).loadPreferences()
      .then(payload => { if (active) setRatingDecimals(payload?.preferences?.rating_decimals); })
      .catch(() => {});
    return () => { active = false; };
  }, [session]);
}
