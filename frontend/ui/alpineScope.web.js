// Web only: Expo has no Alpine page scope. Call `update` with the Alpine data around
// `host` now and whenever a value it reads changes. An island can draw before Alpine
// has started, so wait for it instead of giving up. Returns the cleanup.
export function watchAlpine(host, update) {
  let runner = null;
  const bind = () => {
    const Alpine = window.Alpine;
    if (runner || !Alpine) return;
    runner = Alpine.effect(() => update(Alpine.$data(host)));
  };
  if (window.Alpine) bind();
  else document.addEventListener('alpine:initialized', bind, { once: true });
  return () => {
    document.removeEventListener('alpine:initialized', bind);
    if (runner) window.Alpine.release(runner);
  };
}
