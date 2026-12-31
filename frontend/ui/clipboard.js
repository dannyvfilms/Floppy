/** Fallback for bundlers without a platform variant (the Node render tests).
 * Web resolves clipboard.web.js and iOS and Android resolve clipboard.native.js. */
export async function copyText() {
  return false;
}
