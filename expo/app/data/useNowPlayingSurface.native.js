import { useEffect, useRef, useState } from 'react';
import { AppState, PermissionsAndroid, Platform } from 'react-native';
import { createPoller } from '../../../frontend/ui/poller.mjs';
import { pollEnvironment } from '../../../frontend/ui/pollEnvironment';
import { clearSurface, prepareSurface, surfaceBridge, surfaceIsSigningOut } from './surfaceBridge';
import { notifyPlaybackChanged, subscribePlaybackChanges } from './playbackTransport';

const registrationPath = '/api/v1/playback/surfaces/devices/';

// The native module owns credentials, system callbacks and background delivery.
// Older servers and Expo Go keep the ordinary Home card.
export function useNowPlayingSurface(session, restoring) {
  const [state, setState] = useState(null);
  const sessionRef = useRef(session);
  sessionRef.current = session;
  const user = session?.user?.id ?? session?.user?.username ?? session?.user?.email;
  const identity = session ? `${session.serverUrl}|${user ?? 'unknown'}` : '';

  // A token without a user ID cannot share a snapshot across logins.
  const owner = user == null ? session : identity;

  useEffect(() => {
    if (restoring || !surfaceBridge) return undefined;
    if (!sessionRef.current) {
      clearSurface().catch(() => {});
      setState(null);
      return undefined;
    }
    let cancelled = false;
    let registered = false;
    let localStart = false;
    let busy = false;
    let refreshPending = false;
    let permissionAsked = false;
    let lastFailure = '';
    // Token-only sessions may lack a user identity. Give each session a native
    // random key so it cannot reuse another account's surface credentials.
    const accountKey = user == null ? `${identity}|${surfaceBridge.createAccountNonce()}` : identity;

    async function accept(snapshot) {
      if (cancelled || surfaceIsSigningOut()) return;
      const next = snapshot?.state || null;
      setState({ owner, surface: next });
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
      if (cancelled || surfaceIsSigningOut() || AppState.currentState !== 'active') return;
      if (busy) {
        refreshPending = true;
        return;
      }
      busy = true;
      let step = 'prepare';
      try {
        if (!registered) {
          const device = await prepareSurface(accountKey);
          if (cancelled || surfaceIsSigningOut()) return;
          step = 'register';
          const snapshot = await sessionRef.current.request(registrationPath, {
            method: 'POST',
            json: {
              deviceId: device.deviceId, platform: Platform.OS, osMajor: device.osMajor,
              ...(device.startToken ? { startToken: device.startToken } : {}),
              ...(device.fcmToken ? { fcmToken: device.fcmToken } : {}),
            },
          });
          if (cancelled || surfaceIsSigningOut()) return;
          step = 'configure';
          await surfaceBridge.configure(JSON.stringify({
            accountKey, deviceId: snapshot.deviceId, credential: snapshot.credential,
            serverUrl: sessionRef.current.serverUrl, pushEnabled: snapshot.pushEnabled,
          }));
          if (cancelled || surfaceIsSigningOut()) return;
          registered = true;
          // iOS 17.2 can start remotely. Older versions start while foregrounded.
          localStart = Platform.OS === 'android' || !snapshot.pushEnabled || !device.remoteStart || !device.startToken;
          step = 'sync';
          await accept(snapshot);
        } else {
          step = 'refresh';
          const snapshot = JSON.parse(await surfaceBridge.state());
          if (!snapshot.deviceId) {
            // Keep the last state until it goes stale and retry registration on recovery.
            registered = false;
            return;
          }
          step = 'sync';
          await accept(snapshot);
        }
        lastFailure = '';
      } catch (error) {
        const status = Number.isInteger(error?.status) ? error.status : 0;
        const failure = step + ':' + status;
        if (Platform.OS === 'ios' && failure !== lastFailure) {
          surfaceBridge.reportFailure?.(step, status);
          lastFailure = failure;
        }
        if (error?.status === 404 || error?.status === 409) {
          await clearSurface();
          registered = false;
          if (!cancelled) setState({ owner, surface: null });
        }
        // A disconnected server leaves the last surface to become stale.
      } finally {
        busy = false;
        if (refreshPending) {
          refreshPending = false;
          refresh();
        }
      }
    }

    setState(null);
    refresh();
    const unsubscribe = subscribePlaybackChanges(refresh);
    const nativeChanges = surfaceBridge.addListener('onCheckInChanged', notifyPlaybackChanged);
    const poller = createPoller({ run: refresh, intervalMs: 30000, environment: pollEnvironment });
    return () => {
      cancelled = true;
      unsubscribe();
      nativeChanges.remove();
      poller.stop();
      // Account replacement is handled by prepare, and sign-out waits for clear.
    };
    // A refreshed auth facade for the same account keeps the installation.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [identity, owner, restoring]);

  // Distinguish a pending first fetch from a confirmed empty surface.
  // Never expose the previous server's snapshot during an account change.
  return state?.owner === owner ? state.surface : undefined;
}
