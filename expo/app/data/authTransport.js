import { secureStorage } from './authStorage';
import { createAccountTransport } from './authAccountCore';
import {
  AuthError,
  AUTH_ERROR_CODES,
  buildDeviceVerificationUrl,
  buildProviderLoginUrl,
  createAuthTransport,
  normalizeServerUrl,
  safeRedirectPath,
} from './authTransportCore';
import { setActiveAuthSession } from './authSession';
import { clearSurfaceForSignOut, finishSurfaceSignOut } from './surfaceBridge';

// A browser sends Accept-Language itself and Android's native fetch does not, so
// name the device's language: the server writes prices for it (#2717).
function withDeviceLanguage(options = {}) {
  const language = Intl.DateTimeFormat().resolvedOptions().locale;
  return { ...options, headers: { 'Accept-Language': language, ...options.headers } };
}

export const authTransport = createAuthTransport({
  storage: secureStorage,
  fetchImpl: (url, options) => fetch(url, withDeviceLanguage(options)),
  onSessionChange: setActiveAuthSession,
});

export const accountTransport = createAccountTransport({ auth: authTransport });
export const restoreAuthSession = () => authTransport.restore();
export const signIn = options => authTransport.signIn(options);
export const signUp = options => authTransport.signUp(options);
export const recoverPassword = options => authTransport.recoverPassword(options);
export const signInWithToken = options => authTransport.signInWithToken(options);
export const startDeviceSignIn = options => authTransport.startDeviceSignIn(options);
export const pollDeviceSignIn = options => authTransport.pollDeviceSignIn(options);
export const isBrowserAuth = false;
// Native providers sign in through the device flow so the session returns to the app.
export const beginProviderSignIn = null;
export const signOut = async () => {
  // Start native surface cleanup immediately, while local sign-out proceeds.
  const clearing = clearSurfaceForSignOut();
  try {
    return await authTransport.signOut();
  }
  finally { Promise.resolve(clearing).catch(() => {}).finally(finishSurfaceSignOut); }
};
export const testAuthConnection = options => authTransport.testConnection(options);
export const verifyAuthSession = () => authTransport.verify();
export const fetchAuthConfig = options => authTransport.fetchAuthConfig(options);
export const getAuthState = () => authTransport.getState();
export const getAuthorizedRequest = () => authTransport.getSession();
export const invalidateAuthSession = code => authTransport.invalidate(code || AUTH_ERROR_CODES.SIGNED_OUT);
export {
  AuthError,
  AUTH_ERROR_CODES,
  buildDeviceVerificationUrl,
  buildProviderLoginUrl,
  normalizeServerUrl,
  safeRedirectPath,
};

restoreAuthSession().catch(() => {});
