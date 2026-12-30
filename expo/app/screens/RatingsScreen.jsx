import React, { useCallback, useContext, useMemo } from 'react';
import { ShellBackContext } from '../../../frontend/ui/PageBack';
import { RatingsPageView } from '../../../frontend/pages/RatingsPageView';
import { useRatingsPage } from '../../../frontend/pages/useRatingsPage';
import { useRatingSession } from '../../../frontend/pages/useRatingSession';
import { useRatingSettings } from '../../../frontend/pages/useRatingSettings';
import { RatingStarIcon } from '../../../frontend/ui/RatingStarIcon.native';
import { Screen } from '../components/Screen';
import { getActiveAuthSession } from '../data/authSession';
import { useMobileGridLayout } from '../data/useMobileGridLayout';
import { useCalendarRail } from '../surfaces/CalendarRailControls';
import StatisticsMenu from '../surfaces/StatisticsMenu';
import { renderBrowseSheet } from '../components/AdaptivePresentationSheet';
import { renderNumberWheel } from '../surfaces/TrackDatePanels';
import WindowedRail from '../surfaces/WindowedRail';
import { palette, statisticsPalette } from '../theme';

export const surface = {
  id: 'RATINGS',
  status: 'in_progress',
  title: 'Ratings page: what is left to rate, your ratings, and how they compare',
  where: 'Ratings screen: period and media type controls, coverage, unrated and rated grids, agreement with audiences and critics, and Rapid Rating',
  note: 'The shared RatingsPageView and RatingSession own every tab, the filters and the rating editor; everything loads from and saves to /api/v1/ratings/. Android runtime interaction remains unverified, so the surface stays in progress.',
};

// The web's number keys have no counterpart here: phones have no hardware
// keyboard to rely on, and the stars, number wheel and buttons do the same.
// Similar titles are not links either: the web opens one in a new tab, but here
// the detail screen would replace this one and end the session.
function Session({ page, request, themed }) {
  const state = useRatingSession({ request, session: page.session, onEnd: page.endSession });
  return <RatingsPageView page={page} session={state} palette={themed} Rail={WindowedRail}
    renderWheel={renderNumberWheel} renderStar={RatingStarIcon} />;
}

export default function RatingsScreen({ params }) {
  const auth = getActiveAuthSession();
  const request = useCallback((path, options) => (auth && typeof auth.request === 'function'
    ? auth.request(path, options)
    : Promise.reject(new Error('Sign in to your Floppy server to see your ratings.'))), [auth]);
  const initial = useMemo(() => Object.fromEntries(new URLSearchParams(params?.query || '')), [params?.query]);
  const page = useRatingsPage({ request, initial });
  const mobileGridLayout = useMobileGridLayout();
  const settings = useRatingSettings({ request, onChange: page.refresh });
  // Carve-out: the floating search on the iPhone Duo's rail already leaves space under it, as in History.
  // A session there starts with its tabs, which carry their own padding, so it moves up a little more.
  const rail = useCalendarRail();
  const railBack = useContext(ShellBackContext)?.shown;
  const paddingTop = !rail ? 24 : page.session && railBack ? -20 : -12;
  // The theme palettes are live objects, so they are read on every render.
  const themed = { ...palette, ...statisticsPalette, accentText: palette.accentContrast };
  return <Screen chrome={false} contentStyle={{ paddingTop }}>
    {page.session ? <Session page={page} request={request} themed={themed} />
      : <RatingsPageView page={page} palette={themed} mobileGridLayout={mobileGridLayout}
        settings={settings} renderSheet={renderBrowseSheet} renderWheel={renderNumberWheel}
        Menu={StatisticsMenu} Rail={WindowedRail} />}
  </Screen>;
}
