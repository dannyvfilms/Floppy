// Counts writes sent to the server, so a screen coming back into view knows
// whether what it shows may be out of date.
let version = 0;
const SAFE = new Set(['GET', 'HEAD', 'OPTIONS']);

export function noteRequest(method) {
  if (!SAFE.has(String(method || 'GET').toUpperCase())) version += 1;
}

export function getWriteVersion() {
  return version;
}
