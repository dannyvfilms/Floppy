// Home asks for Now Playing every few seconds. Swapping the answer in rebuilt
// every card, artwork included, so the row flashed even when nothing had
// changed (#2649). A card already on the page takes its new state in place.
const updaters = new WeakMap();

/** Let a mounted card receive newer props. Returns the unregister function. */
export function registerPlaybackCard(host, update) {
  updaters.set(host, update);
  return () => updaters.delete(host);
}

const cardsIn = root => [...root.children].filter(node => node.matches('[data-playback-card-root]'));

function readCard(root, host) {
  const script = [...root.children].find(node => node.id && node.id === host.dataset.propsId);
  return script ? { host, script, props: JSON.parse(script.textContent) } : null;
}

/**
 * Update the cards in `container` from the server's `next` markup.
 * Returns false when the row itself changed (a card started, ended or is not
 * mounted yet), so the caller lets the normal swap happen.
 */
export function refreshPlaybackCards(container, next) {
  const current = cardsIn(container);
  const fresh = cardsIn(next);
  if (!current.length || current.length !== fresh.length) return false;
  const pairs = current.map((host, index) => ({
    update: updaters.get(host), from: readCard(container, host), to: readCard(next, fresh[index]),
  }));
  if (pairs.some(({ update, from, to }) => !update || !from || !to)) return false;
  for (const { update, from, to } of pairs) {
    // Keep the page's own props id: the script and its card stay paired by it.
    for (const { name, value } of [...to.host.attributes]) {
      if (name.startsWith('data-playback-') && from.host.getAttribute(name) !== value) from.host.setAttribute(name, value);
    }
    if (from.script.textContent !== to.script.textContent) from.script.textContent = to.script.textContent;
    update(to.props);
  }
  return true;
}

let installed = false;

export function installPlaybackRefresh() {
  if (installed) return;
  installed = true;
  document.addEventListener('htmx:beforeSwap', event => {
    const { target, xhr, shouldSwap } = event.detail;
    if (!shouldSwap || target?.id !== 'active-playback-container') return;
    // The explicit body keeps the leading props scripts beside their cards.
    const next = new DOMParser().parseFromString(`<body>${xhr.responseText}`, 'text/html').body;
    if (refreshPlaybackCards(target, next)) event.detail.shouldSwap = false;
  });
}
