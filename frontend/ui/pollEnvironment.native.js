import { AppState } from 'react-native';

// Native half of the poller's "is anyone looking?" (see poller.mjs). The web
// reads tab visibility and online state; a phone app is active or it is not,
// and a lost connection shows up as a failed check, which backs off.
export const pollEnvironment = {
  isActive: () => AppState.currentState !== 'background' && AppState.currentState !== 'inactive',
  subscribe(listener) {
    const subscription = AppState.addEventListener('change', listener);
    return () => subscription?.remove();
  },
};
