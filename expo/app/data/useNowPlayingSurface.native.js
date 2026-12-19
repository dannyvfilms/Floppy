import { useEffect, useRef, useState } from 'react';
import { AppState, PermissionsAndroid, Platform } from 'react-native';
import { surfaceBridge, surfaceIsSigningOut } from './surfaceBridge';

const registrationPath = '/api/v1/playback/surfaces/devices/';

// The native module owns credentials, system callbacks and background delivery.
// Older servers and Expo Go keep the ordinary Home card.
export function useNowPlayingSurface(session, restoring) {
  const [state, setState] = useState(null);
  const sessionRef = useRef(session);
  sessionRef.current = session;
  const user = session?.user?.id ?? session?.user?.username ?? session?.user?.email;
  const identity = session ? `${session.serverUrl}|${user ?? 'unknown'}` : '';

  useEffect(() => {
    if (restoring || !surfaceBridge) return undefined;
    if (!sessionRef.current) {
      surfaceBridge.clear();
      setState(null);
      return undefined;
    }
    let cancelled = false;
    let registered = false;
    let localStart = false;
    let busy = false;
    let permissionAsked = false;
    // Token-only sessions may lack a user identity. Give each session a native
    // random key so it cannot reuse another account's surface credentials.
    const accountKey = user == null ? `${identity}|${surfaceBridge.createAccountNonce()}` : identity;

    async function accept(snapshot) {
      if (cancelled || surfaceIsSigningOut()) return;
      const next = snapshot?.state || null;
      setState(next);
      if (Platform.OS === 'android' && next && !permissionAsked && Number(Platform.Version) >= 33) {
        permissionAsked = true;
        if (await surfaceBridge.mayRequestPermission()) {
          await PermissionsAndroid.request(PermissionsAndroid.PERMISSIONS.POST_NOTIFICATIONS);
        }
      }
      if (!cancelled && !surfaceIsSigningOut()) {
        await surfaceBridge.sync(JSON.stringify(next), localStart);
      }
    }

    async function refresh() {
      if (busy || cancelled || surfaceIsSigningOut() || AppState.currentState !== 'active') return;
      busy = true;
      try {
        if (!registered) {
          const device = await surfaceBridge.prepare(accountKey);
          if (cancelled || surfaceIsSigningOut()) return;
          const snapshot = await sessionRef.current.request(registrationPath, {
            method: 'POST',
            json: {
              deviceId: device.deviceId, platform: Platform.OS, osMajor: device.osMajor,
              ...(device.startToken ? { startToken: device.startToken } : {}),
              ...(device.fcmToken ? { fcmToken: device.fcmToken } : {}),
            },
          });
          if (cancelled || surfaceIsSigningOut()) return;
          await surfaceBridge.configure(JSON.stringify({
            accountKey, deviceId: snapshot.deviceId, credential: snapshot.credential,
            serverUrl: sessionRef.current.serverUrl, pushEnabled: snapshot.pushEnabled,
          }));
          if (cancelled || surfaceIsSigningOut()) return;
          registered = true;
          // iOS 17.2 can start remotely. Older versions start while foregrounded.
          localStart = Platform.OS === 'android' || !snapshot.pushEnabled || !device.remoteStart || !device.startToken;
          await accept(snapshot);
        } else {
          const snapshot = JSON.parse(await surfaceBridge.state());
          if (!snapshot.deviceId) {
            // Keep the last state until it goes stale and retry registration on recovery.
            registered = false;
            return;
          }
          await accept(snapshot);
        }
      } catch (error) {
        if (error?.status === 404 || error?.status === 409) {
          surfaceBridge.clear();
          registered = false;
          setState(null);
        }
        // A disconnected server leaves the last surface to become stale.
      } finally { busy = false; }
    }

    setState(null);
    refresh();
    const listener = AppState.addEventListener('change', value => { if (value === 'active') refresh(); });
    const timer = setInterval(refresh, 30000);
    return () => {
      cancelled = true;
      listener.remove();
      clearInterval(timer);
      surfaceBridge.clear();
    };
    // A refreshed auth facade for the same account keeps the installation.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [identity, restoring]);

  return state;
}
