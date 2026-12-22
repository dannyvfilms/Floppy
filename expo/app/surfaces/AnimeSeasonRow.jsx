import React, { useEffect, useMemo, useState } from 'react';
import { useWindowDimensions } from 'react-native';
import { shelfCardWidth } from '../../../frontend/ui/HomeShelves';
import { Rail } from '../../../frontend/ui/Rail';
import { seasonCardItem } from '../data/animeSeasonCards';
import { getActiveAuthSession } from '../data/authSession';
import { routeCardHref } from '../data/serverCardCore';
import { useMobileGridLayout } from '../data/useMobileGridLayout';
import { palette } from '../theme';
import MediaCardSlot from './MediaCardSlot';

const LIMIT = 20;

// Next season as a shelf above the anime Discover rows, the native counterpart
// of the web's /discover/anime-seasons/row fragment. It loads after the rows,
// and stays hidden when MyAnimeList has nothing to show.
export default function AnimeSeasonRow({ navigate }) {
  const auth = getActiveAuthSession();
  const [page, setPage] = useState(null);
  const { width } = useWindowDimensions();
  const mobileGridLayout = useMobileGridLayout();
  useEffect(() => {
    let live = true;
    if (typeof auth?.request !== 'function') return undefined;
    auth.request('/api/v1/discover/anime-seasons/', { query: { season: 'next' } })
      .then(data => { if (live) setPage(data); })
      .catch(() => {});
    return () => { live = false; };
  }, [auth]);
  const items = useMemo(() => (page?.results || []).slice(0, LIMIT).map(seasonCardItem), [page]);
  if (!items.length) return null;
  const cardWidth = shelfCardWidth(width, mobileGridLayout);
  const { year, season, label } = page.season;
  const openCard = model => {
    if (!routeCardHref(model?.href, navigate)) navigate?.('Detail', { item: model });
  };
  return <MediaCardSlot items={items} cardWidth={cardWidth} onOpenDetail={openCard}
    onOpenLink={href => { if (!routeCardHref(href, navigate)) navigate?.('Detail', { href }); }}
    renderRow={(rowItems, renderCard) => <Rail items={rowItems} renderItem={renderCard}
      title={page.labels.rowTitle} titleDetail={label} titleInfo={page.labels.rowInfo}
      onTitlePress={() => navigate?.('AnimeSeasons', { query: { year, season } })}
      itemWidth={cardWidth} showArrows={false} palette={palette}
      accessibilityLabel={`${page.labels.rowTitle} • ${label}`} />} />;
}
