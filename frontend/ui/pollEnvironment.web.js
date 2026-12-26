// Web half of the poller's "is anyone looking?" (see poller.mjs). Native asks
// AppState instead, which is why this is split per platform.
export const pollEnvironment = {
  isActive: () => !document.hidden && navigator.onLine !== false,
  subscribe(listener) {
    document.addEventListener('visibilitychange', listener);
    window.addEventListener('online', listener);
    window.addEventListener('offline', listener);
    return () => {
      document.removeEventListener('visibilitychange', listener);
      window.removeEventListener('online', listener);
      window.removeEventListener('offline', listener);
    };
  },
};
