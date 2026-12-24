import { requireOptionalNativeModule } from 'expo-modules-core';

export const surfaceBridge = requireOptionalNativeModule('NowPlayingSurface');
let signingOut = false;
let clearing = Promise.resolve();

export function clearSurface() {
  const result = clearing.then(() => surfaceBridge?.clear());
  clearing = result.catch(() => {});
  return result;
}

export async function prepareSurface(accountKey) {
  await clearing;
  return surfaceBridge.prepare(accountKey);
}

export function clearSurfaceForSignOut() {
  signingOut = true;
  return clearSurface();
}

export function finishSurfaceSignOut() { signingOut = false; }
export function surfaceIsSigningOut() { return signingOut; }
