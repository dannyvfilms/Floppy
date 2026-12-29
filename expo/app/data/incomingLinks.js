// Only providers with browser redirects in api/fork_views_provider_connect.py.
// Device codes use polling. A callback carries no account or server authority.
const browserProviders = new Set(['trakt', 'simkl', 'mal', 'anilist', 'plex', 'tmdb']);

export function providerReturnUrl(linking, slug) {
  if (!browserProviders.has(slug)) return undefined;
  const url = linking.createURL('connect/' + slug);
  return url === 'floppy-expo://connect/' + slug ? url : undefined;
}

// Browser returns can deliver both events, in either order. Refresh once
// per foreground cycle, including ordinary resumes without a callback.
export function watchProviderReturn(appState, linking, returnTo, refresh) {
  let refreshed = false;
  function once() {
    if (refreshed) return;
    refreshed = true;
    refresh();
  }
  const state = appState.addEventListener('change', next => {
    if (next === 'active') once();
    else refreshed = false;
  });
  const link = returnTo && linking.addEventListener('url', event => {
    if (event?.url === returnTo) once();
  });
  return () => { state.remove(); link?.remove(); };
}

// Hold a launch only during restoration and the first surface fetch. An
// unmatched or signed-out launch must never follow a later login or poll.
export function consumePlaybackLink(pending, id, restoring, session, surface) {
  if (pending.id !== id) {
    pending.id = id;
    pending.owner = null;
    pending.consumed = false;
  }
  if (!id || restoring || pending.consumed) return false;
  if (session && surface === undefined && (!pending.owner || pending.owner === session)) {
    pending.owner = session;
    return false;
  }
  const sameSession = !pending.owner || pending.owner === session;
  pending.owner = null;
  pending.consumed = true;
  return Boolean(session && sameSession && surface?.sessionId === id);
}
