// Browsers have no local network permission to ask for.
export async function ensureLocalNetworkAccess() {
  return true;
}
