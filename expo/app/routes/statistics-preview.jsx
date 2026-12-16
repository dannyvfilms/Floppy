import React from 'react';
import { StatisticsView } from '../../../frontend/pages/StatisticsView';
import { AdaptivePresentationSheet } from '../components/AdaptivePresentationSheet';
import { PreviewFrame } from '../components/PreviewFrame';
import { Screen } from '../components/Screen';
import { SheetBodyScrollView } from '../components/SheetHost';
import StatisticsMenu from '../surfaces/StatisticsMenu';
import { statisticsPalette } from '../theme';

// Review-only route (EXPO_PUBLIC_STATISTICS_PREVIEW=1): the shared Statistics
// summary and streak insight sheets on Expo without a signed-in session.
// Fixture rows only; taps do not write.
const streak = (current, longest, currentEnd, longestEnd, extra = {}) => ({
  current_streak: current,
  current_streak_start: current ? currentEnd : null,
  current_streak_end: current ? currentEnd : null,
  longest_streak: longest,
  longest_streak_start: longestEnd,
  longest_streak_end: longestEnd,
  latest_activity: currentEnd,
  active_days: longest,
  live: true,
  runs: [],
  ...extra,
});

const row = (kind, key, title, current, longest, currentEnd, longestEnd, extra = {}) => ({
  key,
  kind,
  grouping: kind === 'movie' ? 'title' : kind === 'book' ? 'title' : 'track',
  title,
  image: '',
  landscape: '',
  href: '',
  detail: '',
  type_label: kind === 'movie' ? 'Movie' : kind === 'book' ? 'Book' : 'Track',
  ...streak(current, longest, currentEnd, longestEnd),
  ...extra,
});

const movieRows = [
  row('movie', 'item:1', 'The Quiet Orbit', 4, 9, '2026-12-13', '2026-12-09'),
  row('movie', 'item:2', 'Harbour Lights', 2, 7, '2026-12-13', '2026-12-07'),
  row('movie', 'item:3', 'A Very Long Film Title About the Sea', 0, 5, '2026-12-07', '2026-12-03'),
  row('movie', 'item:4', 'Return to Sender', 1, 3, '2026-12-13', '2026-12-13'),
];
const bookRows = [
  row('book', 'item:5', 'The Reading Year', 3, 8, '2026-12-13', '2026-12-08'),
  row('book', 'item:6', 'Small Chapters', 0, 4, '2026-12-10', '2026-12-10'),
];
const musicRows = [
  row('music', 'music:1', 'Night Drive', 2, 6, '2026-12-13', '2026-12-06', { detail: 'The Signals · After Hours' }),
  row('music', 'music:2', 'Morning Light', 0, 3, '2026-12-08', '2026-12-08', { detail: 'The Signals · After Hours' }),
];
const albumRows = [
  row('music', 'album:1', 'After Hours', 2, 6, '2026-12-13', '2026-12-06', { detail: 'The Signals', grouping: 'album' }),
];
const artistRows = [
  row('music', 'artist:1', 'The Signals', 2, 6, '2026-12-13', '2026-12-06', { grouping: 'artist' }),
];

const byType = {
  movie: {
    kind: 'movie', label: 'Movies', singular_label: 'Movie', color: '#f59e0b',
    streak: streak(4, 9, '2026-12-13', '2026-12-09'),
    grouping: 'title',
    groupings: [{ id: 'title', label: 'Movie', default: true, count: movieRows.length }],
    rankings: { title: movieRows }, content_count: movieRows.length,
  },
  book: {
    kind: 'book', label: 'Books', singular_label: 'Book', color: '#10b981',
    streak: streak(3, 8, '2026-12-13', '2026-12-08'),
    grouping: 'title',
    groupings: [{ id: 'title', label: 'Book', default: true, count: bookRows.length }],
    rankings: { title: bookRows }, content_count: bookRows.length,
  },
  music: {
    kind: 'music', label: 'Music', singular_label: 'Music', color: '#fb7185',
    streak: streak(2, 6, '2026-12-13', '2026-12-06'),
    grouping: 'track',
    groupings: [
      { id: 'track', label: 'Tracks', default: true, count: musicRows.length },
      { id: 'album', label: 'Albums', default: false, count: albumRows.length },
      { id: 'artist', label: 'Artists', default: false, count: artistRows.length },
    ],
    rankings: { track: musicRows, album: albumRows, artist: artistRows },
    content_count: musicRows.length,
  },
};

const insights = {
  streaks: {
    overall: streak(4, 9, '2026-12-13', '2026-12-09'),
    by_type: byType,
    top_content: [movieRows[0], bookRows[0], musicRows[0]],
    range: { live: true, start: '2026-11-15', end: '2026-12-13' },
  },
};

const model = {
  range: {
    selected: 'Last 12 Months', label: 'Last 12 Months',
    options: [{ value: 'Last 12 Months', label: 'Last 12 Months' }],
  },
  mediaTypes: { selected: [], options: [] },
  summary: {
    total: 12, completed: 5, totalMinutes: 1800, totalHours: 30, totalDays: 1,
    hasScore: true, averageScore: 8.2, mostActiveDayLabel: 'Wednesday',
    currentStreak: 4, currentStreakStart: '2026-12-10', currentStreakEnd: '2026-12-13',
    longestStreak: 9, longestStreakStart: '2026-12-01', longestStreakEnd: '2026-12-09',
    latestActivity: '2026-12-13', activeDayCount: 14, streakLive: true,
  },
  scaleMax: 10,
  rangeDays: 29,
  insights,
  highlightGoals: {},
};

export default function StatisticsPreview() {
  const sheet = ({ open, title, subtitle, onClose, onDismissed, back, children }) => (
    <AdaptivePresentationSheet
      isPresented={open} onDismiss={onClose} onClose={onClose} onDismissed={onDismissed}
      title={title} subtitle={subtitle} back={back}
      containerColor={statisticsPalette.background} titleColor={statisticsPalette.text}
      subtitleColor={statisticsPalette.textMuted}>
      <SheetBodyScrollView testID="stats-ranking-scroll"
        contentContainerStyle={{ paddingHorizontal: 16, paddingBottom: 16, gap: 12 }}>
        {children}
      </SheetBodyScrollView>
    </AdaptivePresentationSheet>
  );
  return <PreviewFrame>
    <Screen chrome={false}>
      <StatisticsView
        model={model}
        ToolbarMenu={StatisticsMenu}
        palette={statisticsPalette}
        labels={{ title: 'Statistics', subtitle: 'Streak insight preview' }}
        sections={['summary']}
        title="Statistics"
        subtitle="Streak insight preview"
        renderToolbarControls={() => null}
        renderRankingSheet={sheet}
        onSelectHighlight={() => {}} />
    </Screen>
  </PreviewFrame>;
}
