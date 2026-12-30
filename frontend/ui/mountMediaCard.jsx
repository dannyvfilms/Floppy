import React, { useEffect, useState } from 'react';
import { mountRoot } from '../settings/root';
import { watchAlpine } from './alpineScope.web';
import { MediaCard } from './MediaCard.web';

// Bulk selection lives in the page's Alpine scope (selectMode, isItemSelected,
// toggleItemSelected). Mirror it here instead of keeping a second copy.
function useSelection(host, itemId) {
  const [state, setState] = useState({ active: false, selected: false });
  useEffect(() => {
    if (itemId == null) return undefined;
    return watchAlpine(host, scope => setState({
      active: !!scope.selectMode, selected: !!scope.isItemSelected?.(itemId),
    }));
  }, [host, itemId]);
  if (itemId == null) return undefined;
  return { ...state, toggle: () => window.Alpine?.$data(host).toggleItemSelected(itemId) };
}

function Card({ host, props, slots }) {
  const selection = useSelection(host, props.model.bulkItemId);
  return <MediaCard model={props.model} slots={slots} labels={props.labels} selection={selection}
    host={host} standalone={false} />;
}

export function mountMediaCard(host, props) {
  const slots = {};
  if (props.model.layout === 'row') {
    for (const name of ['meta', 'actions']) {
      if (name !== 'actions' || !props.model.actions) slots[name] = host.querySelector(`[data-card-slot-source="${name}"]`);
    }
  }
  const restore = mountRoot(host, <Card host={host} props={props} slots={slots} />);
  // The release-year loader runs once per page or swap, often before this mount.
  window.loadVisibleReleaseYears?.();
  return () => { restore(); };
}
