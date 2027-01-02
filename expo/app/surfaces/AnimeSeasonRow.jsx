import React, { useEffect, useMemo, useState } from 'react';
import { useWindowDimensions } from 'react-native';
import { ShelfSkeleton, shelfCardWidth } from '../../../frontend/ui/HomeShelves';
import { seasonCardItem } from '../data/animeSeasonCards';
import { getActiveAuthSession } from '../data/authSession';
import { routeCardHref } from '../data/serverCardCore';
import { useMobileGridLayout } from '../data/useMobileGridLayout';
import { palette } from '../theme';
import MediaCardSlot from './MediaCardSlot';
import WindowedRail from './WindowedRail';

const LIMIT = 20;

// Next season as a shelf above the anime Discover rows, the native counterpart
// of the web's /discover/anime-seasons/row fragment. It loads after the rows,
// and is left out when MyAnimeList has nothing to show.
export default function AnimeSeasonRow({ navigate }) {
  const auth = getActiveAuthSession();
  const [page, setPage] = useState(null);
  const [settled, setSettled] = useState(false);
  const { width } = useWindowDimensions();
  const mobileGridLayout = useMobileGridLayout();
  useEffect(() => {
    let live = true;
    if (typeof auth?.request !== 'function') { setSettled(true); return undefined; }
    auth.request('/api/v1/discover/anime-seasons/', { query: { season: 'next' } })
      .then(data => { if (live) setPage(data); })
      .catch(() => {})
      .finally(() => { if (live) setSettled(true); });
    return () => { live = false; };
  }, [auth]);
  const items = useMemo(() => (page?.results || []).slice(0, LIMIT).map(seasonCardItem), [page]);
  const cardWidth = shelfCardWidth(width, mobileGridLayout);
  // Hold the shelf's place while it loads, so the rows below do not move.
  if (!settled) return <ShelfSkeleton palette={palette} itemWidth={cardWidth} />;
  if (!items.length) return null;
  const { year, season, label } = page.season;
  const openCard = model => {
    if (!routeCardHref(model?.href, navigate, model)) navigate?.('Detail', { item: model });
  };
  return <MediaCardSlot items={items} cardWidth={cardWidth} onOpenDetail={openCard}
    onOpenLink={href => { if (!routeCardHref(href, navigate)) navigate?.('Detail', { href }); }}
    renderRow={(rowItems, renderCard) => <WindowedRail items={rowItems} renderItem={renderCard}
      title={page.labels.rowTitle} titleDetail={label} titleInfo={page.labels.rowInfo}
      onTitlePress={() => navigate?.('AnimeSeasons', { query: { year, season } })}
      itemWidth={cardWidth} palette={palette}
      accessibilityLabel={`${page.labels.rowTitle} • ${label}`} />} />;
}
