// Expo Router calls this for both native launch and resume. Provider returns
// refresh the mounted screen only. A cold return goes through normal auth.
export function redirectSystemPath({ path, initial }) {
  // Keep local Expo review URLs usable without exposing previews in release builds.
  if (typeof __DEV__ !== 'undefined' && __DEV__ &&
      /^(?:exps?:\/\/[^/]+\/--\/|floppy-expo:\/\/|\/)[a-z-]+-preview\/?(?:[?#].*)?$/.test(path)) return path;
  const playback = /^floppy-expo:\/\/now-playing\?session=([a-f0-9]{64})$/.exec(path);
  if (playback) return '/?playbackSession=' + playback[1];
  // An empty warm result leaves the stack intact, including the connect form.
  return initial ? '/' : '';
}
