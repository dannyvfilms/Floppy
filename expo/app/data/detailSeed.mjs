// What a tapped card already knows about its title page, so the page can name
// it before the server answers. Only a card for that same page qualifies.
export function detailSeed(card, path) {
  const title = card?.title;
  const own = String(card?.href || '').split(/[?#]/)[0];
  if (typeof title !== 'string' || !title || (path && own !== path)) return null;
  const image = card.image?.src || card.image;
  return { title, image: { src: typeof image === 'string' ? image : '' } };
}
