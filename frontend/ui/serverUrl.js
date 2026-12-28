// Resolve a server-relative path against the signed-in server. The web passes no server and keeps the path.
export function resolveServerUrl(path, serverUrl) {
  if (!path || typeof path !== 'string') return path;
  if (/^(?:https?:|data:|\/\/)/i.test(path) || !serverUrl) return path;
  try {
    return new URL(path.startsWith('/') ? path : `/${path}`, serverUrl).href;
  } catch {
    return `${String(serverUrl).replace(/\/+$/, '')}${path.startsWith('/') ? '' : '/'}${path}`;
  }
}
