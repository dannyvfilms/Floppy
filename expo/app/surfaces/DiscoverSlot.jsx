import { useClickableMediaCards, useMobileGridLayout } from '../data/useMobileGridLayout';
import React, { useEffect, useMemo, useState } from 'react';
import { Platform, useWindowDimensions } from 'react-native';
import { actionIcons } from '../../../frontend/ui/actionIcons';
import { Icon } from '../../../frontend/ui/Icon';
import { useAccountDisplay } from '../data/accountDisplay';
import { createListTransport } from '../data/listTransport';
import { shelfCardWidth } from '../../../frontend/ui/HomeShelves';
import { DiscoverListPicker } from './DiscoverListPicker';
import WindowedRail from './WindowedRail';
import AnimeSeasonRow from './AnimeSeasonRow';
import { defaultLabels } from '../../../frontend/discover/DiscoverScreen';
import { mediaCardPalette, palette } from '../theme';
import { useDiscoverPage } from '../../../frontend/pages/useDiscoverPage';
import { getActiveAuthSession, subscribeAuthSession } from '../data/authSession';
import { listsFromPayload } from '../data/listTransportCore';
import {
  createDiscoverTransport,
  discoverMediaOptionsFromPayload,
  loadDiscoverPage,
} from '../data/discoverTransport';

export const surface = {
  id: 'DISCOVER',
  title: 'Discover rows, tabs and feedback',
  where: 'Discover',
  status: 'in_progress',
  note: 'The shared DiscoverView owns the page heading and its actions, media-type chips, recommendation shelves, hidden grid and empty/loading/error states; the screen floats the shared result toast. Rows, the media-type chips and the rebuilding flag come from /api/v1/discover/; the hidden grid (with artwork) from /api/v1/discover/hidden/. The page state is the shared useDiscoverPage. Refresh queues /api/v1/discover/refresh/ and polls /api/v1/discover/status/ until the rebuild finishes, then reloads. Planning posts the candidate to /api/v1/media/{type}/ and its undo deletes that entry. Hide sends the candidate identity to /api/v1/discover/hidden/ and undo unhides the returned item id; unhide undo hides it again. The screen follows sign-in changes. Browser interaction and iOS/Android runtime passes were not run.',
};

const labels = defaultLabels;

export function useDiscoverSurface({ navigate, transport: injectedTransport } = {}) {
  const [session, setSession] = useState(() => getActiveAuthSession());
  useEffect(() => subscribeAuthSession(setSession), []);
  const transport = useMemo(
    () => injectedTransport || createDiscoverTransport(session ? { auth: session } : {}),
    [injectedTransport, session],
  );
  const serverMode = transport.mode === 'server';
  const pageTransport = useMemo(() => ({
    load: tab => loadDiscoverPage(transport, tab),
    status: tab => transport.loadStatus(tab).then(status => ({ refreshing: !!status?.is_refreshing })),
    refresh: tab => transport.refresh(tab),
  }), [transport]);
  const { page, act, showToast, dropCard, toastProps, viewProps } = useDiscoverPage({
    transport: pageTransport, enabled: serverMode, labels,
    unavailable: 'Sign in to your Floppy server to load Discover.',
  });
  const { width } = useWindowDimensions();
  const mobileGridLayout = useMobileGridLayout();
  const display = useAccountDisplay();
  // The web card hides its year and match line on a compact phone grid.
  const bare = width <= 768 && display.compact;
  // The person's "clickable media cards" preference decides whether the first tap
  // shows the card's quick actions (Planning, Hide, Lists) or opens it, as on Home.
  const clickable = useClickableMediaCards();
  const rows = useMemo(() => page.rows.map(row => ({ ...row, items: row.items.map(item => ({
    ...item,
    ...(bare ? { lines: [] } : null),
    actions: item.actions ? { ...item.actions, clickable } : item.actions,
  })) })), [page.rows, bare, clickable]);
  const [listPicker, setListPicker] = useState(null);

  // The card leaves its shelf at once; a failure reads the shelves again.
  function change(cardItem, request, describe, failure) {
    dropCard(cardItem.cardKey);
    act(() => request().then(describe, cause => {
      throw Object.assign(new Error(cause?.message || failure), { reload: true });
    }));
  }

  function runAction(cardItem, action) {
    if (!action) return;
    if (!serverMode) {
      showToast('Sign in to use Discover actions.');
      return;
    }
    const identity = cardItem.identity || {};
    const { title, itemId } = cardItem;
    const image = identity.image || cardItem.image?.src;
    if (action.action === 'lists') {
      openListPicker(cardItem);
    } else if (action.action === 'planning') {
      const entry = { mediaType: identity.mediaType || cardItem.mediaType, source: identity.source, mediaId: identity.mediaId };
      change(cardItem, () => transport.plan({ ...entry, title, image }),
        () => ({ message: `Added "${title}" to Planning.`, undo: () => transport.unplan(entry) }),
        `Could not add "${title}" to Planning.`);
    } else if (action.action === 'dismiss') {
      if (!itemId && !identity.mediaId) {
        showToast('This Discover row does not expose an item identity, so it cannot be hidden.');
        return;
      }
      change(cardItem, () => transport.hide({ itemId, identity, title, image }),
        result => ({
          message: `Hidden "${title}" from Discover.`,
          undo: () => transport.unhide({ itemId: result?.item_id ?? itemId }),
        }),
        `Could not hide "${title}".`);
    } else if (action.action === 'unhide') {
      change(cardItem, () => transport.unhide({ itemId }),
        () => ({ message: `Unhid "${title}" from Discover.`, undo: () => transport.hide({ itemId }) }),
        `Could not unhide "${title}".`);
    }
  }

  // "Add to custom lists": the lists the account can edit, then a PUT for the
  // chosen one (the same route the web's list modal toggles).
  function openListPicker(cardItem) {
    const lists = createListTransport(session ? { auth: session } : {});
    // A dismissed load or save must never replace a newer picker, even for the same card.
    const request = { card: cardItem, title: cardItem.title, lists: [], loading: true, error: '', savingId: null };
    setListPicker(request);
    lists.load().then(payload => {
      const rows = listsFromPayload(payload, session?.user?.username).filter(list => list.canEdit && !list.isSmart);
      setListPicker(current => (current === request ? { ...current, lists: rows, loading: false } : current));
    }).catch(cause => {
      setListPicker(current => (current === request ? { ...current, loading: false, error: cause?.message || 'Your lists could not be loaded.' } : current));
    });
  }

  function chooseList(list) {
    const target = listPicker?.card;
    if (!target || listPicker.savingId != null) return;
    const saving = { ...listPicker, savingId: list.id, error: '' };
    setListPicker(saving);
    createListTransport(session ? { auth: session } : {}).addItem({ listId: list.id, item: target }).then(() => {
      setListPicker(current => current === saving ? null : current);
      showToast(`Added "${target.title}" to ${list.name}.`);
    }).catch(cause => {
      setListPicker(current => (current === saving ? { ...current, savingId: null, error: cause?.message || `Could not add "${target.title}" to ${list.name}.` } : current));
    });
  }

  return {
    ...viewProps,
    ...toastProps,
    mediaOptions: viewProps.mediaOptions.length ? viewProps.mediaOptions : discoverMediaOptionsFromPayload(),
    lead: viewProps.shownMediaType === 'anime' ? <AnimeSeasonRow navigate={navigate} /> : null,
    rows,
    mobileGridLayout,
    itemWidth: shelfCardWidth(width, mobileGridLayout),
    railComponent: WindowedRail,
    // Material filter chips are outlined at rest; iOS and web fill them.
    outlineChips: Platform.OS === 'android',
    labels,
    palette: { ...palette, ...mediaCardPalette, arrow: palette.textSecondary, arrowDisabled: palette.surfaceMuted, loading: palette.accent, focus: palette.accent },
    renderActionIcon: action => {
      const spec = action.action === 'planning' ? actionIcons.bookmarkPlus
        : action.action === 'dismiss' ? actionIcons.eyeOff
          : action.action === 'lists' ? actionIcons.listAdd : null;
      return spec ? <Icon spec={spec} color={palette.accentContrast} size={16} /> : null;
    },
    onOpenCard: (href, model) => navigate?.('Detail', { item: model }),
    onAction: runAction,
    children: <DiscoverListPicker picker={listPicker} onChoose={chooseList}
      onRetry={() => openListPicker(listPicker.card)} onClose={() => setListPicker(null)} />,
  };
}
