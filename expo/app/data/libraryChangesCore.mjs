export const LIVE_PATH = '/api/v1/live/';

/** One round of the change check, for usePoller. */
export function createChangeCheck({ request, onChange }) {
  let seen = null;
  return async ({ isCurrent }) => {
    let stamp;
    try {
      ({ stamp } = await request(LIVE_PATH));
    } catch (error) {
      // Servers from before this endpoint: the page still refreshes when opened.
      if (error?.status === 404) return false;
      throw error;
    }
    if (!isCurrent()) return false;
    if (seen !== null && stamp !== seen && onChange() === false) return true;
    seen = stamp;
    return true;
  };
}
