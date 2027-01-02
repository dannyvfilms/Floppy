import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useWindowDimensions } from 'react-native';
import { shelfCardWidth } from '../../../frontend/ui/HomeShelves';
import WindowedRail from './WindowedRail';
import MediaCardSlot from './MediaCardSlot';
// Named with its extension: a bare name picks the server page's .web.jsx adapter on web.
import { SearchResults } from '../../../frontend/ui/SearchResults.jsx';
import { MediaCard } from '../../../frontend/ui/MediaCard';
import { mergeSearchRowPage, onlineRowParams, searchRowParams } from '../../../frontend/ui/searchRows';
import { personOptions, searchFilterParams, SEARCH_FILTER_TYPES, useSearchFilterBar } from '../../../frontend/ui/searchFilters';
import { getActiveAuthSession, subscribeAuthSession } from '../data/authSession';
import { createSearchTransport } from '../data/searchTransport';
import { musicCreateFromHref, routeCardHref } from '../data/serverCardCore';
import { useMobileGridLayout } from '../data/useMobileGridLayout';
import { palette } from '../theme';

export const surface = {
  id: 'SEARCH-RESULTS',
  status: 'ported',
  title: 'Search results as Home shelves',
  where: 'Search results',
  note: 'Search results are Home\'s shelves: your library first, then one row per provider that has results, drawn by the shared SearchResults with Home\'s rail, card and card width (including the Mobile Grid preference). The rows come from the same server builder as the web page.',
};

// The server's rows are read the way the web page reads them: one request for the rows, and
// one per "load more". The Django search view reads the session; a token sign-in reads the
// same rows from the API.
const resultsPath = session => (session.authType === 'token' ? '/api/v1/search/results/' : '/search/results');

export default function SearchResultsSlot({ query = '', mediaType = 'all', onOpenDetail, navigate, focusRowId, onFocusRow, filters: chosenFilters, onChangeFilters }) {
  const { width } = useWindowDimensions();
  const mobileGridLayout = useMobileGridLayout();
  const itemWidth = shelfCardWidth(width, mobileGridLayout);
  const [session, setSession] = useState(() => getActiveAuthSession());
  const [view, setView] = useState({ state: 'loading', props: {} });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => subscribeAuthSession(setSession), []);
  const filterQuery = JSON.stringify(chosenFilters || {});
  const [filterBar, onChangeFilter] = useSearchFilterBar(view.props.filterBar, onChangeFilters);
  // The rows on screen load more with the search they came from, not one still on its way.
  const loaded = useMemo(() => ({ ...view.search, filters: searchFilterParams(view.props.filterBar) }),
    [view.search, view.props.filterBar]);
  const shown = useRef('');

  useEffect(() => {
    const trimmed = String(query || '').trim();
    if (!trimmed && !SEARCH_FILTER_TYPES.includes(mediaType)) {
      setView({ state: 'empty', props: { empty: { title: 'Search your library', body: 'Type something to search your library and your providers.' } } });
      return undefined;
    }
    if (!session || typeof session.request !== 'function') {
      setView({ state: 'empty', props: { empty: { title: 'Sign in to search', body: 'Connect your Floppy server to search your library.' } } });
      return undefined;
    }
    let cancelled = false;
    // A filter change keeps the results in place until the new ones arrive.
    const search = `${trimmed}|${mediaType}|${attempt}`;
    if (shown.current !== search) setView({ state: 'loading', props: {} });
    shown.current = search;
    session.request(resultsPath(session), { query: { ...JSON.parse(filterQuery), q: trimmed, media_type: mediaType } })
      .then(payload => { if (!cancelled) setView({ state: payload.state || 'ready', props: payload, search: { query: trimmed, mediaType } }); })
      .catch(() => { if (!cancelled) setView(current => ({ ...current, state: 'error' })); });
    return () => { cancelled = true; };
  }, [session, query, mediaType, attempt, filterQuery]);

  const onLoadMore = useCallback(async row => {
    const payload = await session.request(resultsPath(session), {
      query: searchRowParams(row, loaded),
    });
    return payload.row ? mergeSearchRowPage(row, payload.row) : null;
  }, [session, loaded]);

  const onSearchPeople = useCallback((_section, text) => session.request('/api/v1/people/search/', {
    query: { query: text },
  }).then(personOptions), [session]);

  const onLoadOnlineRow = useCallback(source => session.request(resultsPath(session), {
    query: onlineRowParams(source, loaded),
  }), [session, loaded]);

  const transport = useMemo(() => createSearchTransport(session ? { auth: session } : {}), [session]);
  const [creating, setCreating] = useState(false);

  const openCard = useCallback(async item => {
    const card = item?.card;
    // Online music artists and albums are created from the provider id first.
    const create = musicCreateFromHref(card?.href);
    if (create && navigate) {
      setCreating(true);
      try {
        const made = await transport.createMusic(create);
        navigate('Music', { artistId: made.artist_id, ...(made.album_id ? { albumId: made.album_id } : {}) });
      } catch {
        setView({ state: 'error', props: { labels: { errorBody: 'Could not add this entry.' } } });
      } finally {
        setCreating(false);
      }
      return;
    }
    if (!navigate || !routeCardHref(card?.href, navigate, card)) onOpenDetail?.(card);
  }, [onOpenDetail, navigate, transport]);

  const renderCard = useCallback(item => {
    const card = item.card;
    const identity = card?.quickStatus?.identity;
    // Music and other specialized cards keep their existing detail navigation.
    if (!identity) return <MediaCard model={card} palette={palette} width={itemWidth}
      onOpen={() => openCard(item)} onOpenLink={() => openCard(item)} onAction={() => openCard(item)} />;
    const model = { ...card, identity, actions: card?.actions && {
      ...card.actions, items: card.actions.items.map(action => ({ ...action, media: identity })),
    } };
    return <MediaCardSlot items={[{ key: item.key || card.cardKey || card.href, model }]}
      cardWidth={itemWidth} gridGap={0} onOpenDetail={() => openCard(item)}
      onOpenLink={href => { if (!navigate || !routeCardHref(href, navigate, card)) openCard(item); }} />;
  }, [itemWidth, navigate, openCard]);

  // The reviewed Expo results use the shared shelf card, rather than a Library grid host.
  // Web keeps its existing card adapter and in-place actions.
  return <SearchResults
    {...view.props}
    state={creating ? 'loading' : view.state}
    palette={palette}
    itemWidth={itemWidth}
    renderCard={renderCard}
    onOpenCard={openCard}
    onOpenLink={(_href, item) => openCard(item)}
    onAction={(_action, item) => openCard(item)}
    railComponent={WindowedRail}
    filterBar={filterBar}
    onChangeFilter={onChangeFilter}
    onSearchPeople={onSearchPeople}
    onLoadMore={onLoadMore}
    onLoadOnlineRow={onLoadOnlineRow}
    focusRowId={focusRowId}
    onFocusRow={onFocusRow}
    onRetry={() => setAttempt(current => current + 1)}
  />;
}
