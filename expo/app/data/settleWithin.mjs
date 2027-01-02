export const PENDING = Symbol('pending');

// An optional extra gets this long to arrive before the page shows without it,
// so an answer that is nearly there does not make the page jump.
export const OPTIONAL_GRACE_MS = 300;

export function settleWithin(promise, ms = OPTIONAL_GRACE_MS) {
  let timer;
  return Promise.race([
    promise,
    new Promise(resolve => { timer = setTimeout(() => resolve(PENDING), ms); }),
  ]).finally(() => clearTimeout(timer));
}
