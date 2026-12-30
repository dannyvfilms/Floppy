// A card model from the Anime Seasons API, with the identity the native card
// actions need (the same adaptation the native search results make).
export function seasonCardItem(result) {
  const card = result.card || {};
  const identity = card.quickStatus?.identity;
  const model = identity ? { ...card, identity, actions: card.actions && {
    ...card.actions, items: card.actions.items.map(action => ({ ...action, media: identity })),
  } } : card;
  return { key: result.key, model };
}
