import { requireOptionalNativeModule } from 'expo-modules-core';

export const surfaceBridge = requireOptionalNativeModule('NowPlayingSurface');
let signingOut = false;

export function clearSurfaceForSignOut() {
  signingOut = true;
  surfaceBridge?.clear();
}

export function finishSurfaceSignOut() { signingOut = false; }
export function surfaceIsSigningOut() { return signingOut; }
