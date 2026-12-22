import { useSyncExternalStore } from 'react';

// Reads a personTagsCore store; the same hook serves web and native.
export function usePersonTags(store) {
  return useSyncExternalStore(store.subscribe, store.getState, store.getState);
}
