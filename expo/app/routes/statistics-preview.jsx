import React, { useState } from 'react';
import { useLocalSearchParams } from 'expo-router';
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

const ratingRows = [
  ['movie', 'Inception', 8, 'https://image.tmdb.org/t/p/w500/9gk7adHYeDvHkCSEqAvQNLV5Uge.jpg'],
  ['movie', 'Interstellar', 9, 'https://image.tmdb.org/t/p/w500/gEU2QniE6E77NI6lCU6MxlNBvIx.jpg'],
  ['movie', 'The Dark Knight', 8, 'https://image.tmdb.org/t/p/w500/qJ2tW6WMUDux911r6m7haRef0WH.jpg'],
  ['movie', 'Arrival', 7.5], ['movie', 'Moon', 8], ['movie', 'Solaris', 6],
  ['movie', 'Contact', 7.5], ['movie', 'Gravity', 8], ['movie', 'Alien', 9], ['movie', 'Blade Runner', 10],
  ['game', 'Wii Sports', 8.5, 'https://images.igdb.com/igdb/image/upload/t_cover_big/co1wyy.jpg'],
  ['game', 'Mario Galaxy', 8.5], ['game', 'Wii Play', 7], ['game', 'Mario Kart Wii', 9],
  ['game', 'Metroid Prime', 10], ['game', 'Zero score example', 0],
].map(([kind, title, score, image = ''], index) => ({
  key: `rating:${kind}:${index}`, kind, title, score, image, href: '', typeLabel: kind === 'movie' ? 'Movie' : 'Game',
}));
const ratingTypes = Object.fromEntries(['movie', 'game'].map(kind => {
  const rows = ratingRows.filter(row => row.kind === kind);
  const distribution = Array(11).fill(0);
  const exact = new Map();
  for (const row of rows) {
    distribution[Math.floor(row.score)]++;
    exact.set(row.score, (exact.get(row.score) || 0) + 1);
  }
  return [kind, { label: kind === 'movie' ? 'Movies' : 'Games', total: rows.length + 1,
    scoreCount: rows.length, scoreSum: rows.reduce((sum, row) => sum + row.score, 0),
    distribution, exactScores: [...exact] }];
}));
const ratingGroups = nameFor => Object.fromEntries(['movie', 'game'].map(kind => {
  const groups = new Map();
  for (const row of ratingRows.filter(entry => entry.kind === kind)) {
    for (const title of nameFor(row)) {
      const group = groups.get(title) || { kind, group: title.toLowerCase(), title, count: 0, scoreTenths: 0, rows: [] };
      group.count++; group.scoreTenths += Math.round(row.score * 10); group.rows.push(row.key);
      groups.set(title, group);
    }
  }
  return [kind, [...groups.values()]];
}));
const rankings = {
  available: ['movie', 'game'], ratingScale: 10,
  interestModes: { mediaTypes: 'Media Types', genres: 'Genres', platforms: 'Platforms' },
  ratingContributorRows: Object.fromEntries(ratingRows.map(row => [row.key, row])),
  ratingInterests: {
    mediaTypes: ratingGroups(row => [row.kind === 'movie' ? 'Movies' : 'Games']),
    genres: ratingGroups(row => [row.kind === 'movie' ? 'Science Fiction' : 'Adventure']),
    platforms: ratingGroups(row => row.kind === 'game' ? ['Nintendo Wii'] : []),
  },
};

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
  ratingLabels: Array.from({ length: 11 }, (_, index) => String(index)),
  scaleMax: 10,
  types: ratingTypes,
  streaks: {
    overall: streak(4, 9, '2026-12-13', '2026-12-09'),
    by_type: byType,
    top_content: [movieRows[0], bookRows[0], musicRows[0]],
    range: { live: true, start: '2026-11-15', end: '2026-12-13' },
  },
};

const model = {
  rankings,
  range: {
    selected: 'Last 30 Days', label: 'Last 30 Days',
    options: [{ value: 'Last 30 Days', label: 'Last 30 Days' }],
  },
  mediaTypes: { selected: [], options: [] },
  summary: {
    total: 20, completed: 5, totalMinutes: 1800, totalHours: 30, totalDays: 1,
    hasScore: true, averageScore: 8.1, mostActiveDayLabel: 'Wednesday',
    currentStreak: 4, currentStreakStart: '2026-12-10', currentStreakEnd: '2026-12-13',
    longestStreak: 9, longestStreakStart: '2026-12-01', longestStreakEnd: '2026-12-09',
    latestActivity: '2026-12-13', activeDayCount: 14, streakLive: true,
  },
  scaleMax: 10,
  rangeDays: 29,
  insights,
  highlightGoals: {},
};

// Calendar-day activity fixture for reviewing the same sheet without a server.
const activityItems = [
  ['game', 'The Witcher 3', 1500, 'Role Playing', 'Nintendo Switch'],
  ['game', 'Celeste', 900, 'Platformer', 'Nintendo Switch'],
  ['movie', 'Inception', 840, 'Science Fiction'],
  ['movie', 'Arrival', 600, 'Science Fiction'],
  ['music', 'Night Drive', 540, 'Electronic'],
  ['music', 'Morning Light', 300, 'Electronic'],
  ['book', 'The Reading Year', 240, 'Fiction'],
  ['book', 'Small Chapters', 120, 'Fiction'],
  ['podcast', 'The Daily Signal', 180, 'Technology'],
].map(([kind, title, minutes, genre, platform], index) => ({
  key: `activity:${index}`, kind, title, minutes, genre, platform, count: 1,
  typeLabel: { game: 'Game', movie: 'Movie', music: 'Music', book: 'Book', podcast: 'Podcast' }[kind],
  image: title === 'Inception' ? ratingRows[0].image : title === 'The Witcher 3' ? ratingRows[10].image : '',
  href: '',
}));
const activityKinds = ['game', 'movie', 'music', 'book', 'podcast'];
const activityTypes = Object.fromEntries(activityKinds.map((kind, index) => {
  const rows = activityItems.filter(row => row.kind === kind);
  const minutes = rows.reduce((total, row) => total + row.minutes, 0);
  const label = ['Games', 'Movies', 'Music', 'Books', 'Podcasts'][index];
  return [kind, { ...ratingTypes[kind], label, minutes,
    color: ['#eab308', '#f59e0b', '#fb7185', '#10b981', '#a78bfa'][index],
    activeRuns: [[20400 + index, 8]],
    rates: { primary: { unit: 'Hours', total: minutes / 60, per_day: minutes / 1800,
      per_month: minutes / 60, per_year: minutes / 60 },
    secondary: { unit: 'Plays', total: rows.length, per_day: rows.length / 30 } },
    playsByYear: { 2025: 4, 2026: rows.length },
    ...(kind === 'podcast' ? { longest: [{ title: 'The Daily Signal', duration: '3h 0min' }] } : {}),
  }];
}));
const activityGroups = Object.fromEntries(['mediaTypes', 'genres', 'platforms', 'artists', 'albums'].map(mode => [
  mode, Object.fromEntries(activityKinds.map(kind => {
    const groups = new Map();
    for (const row of activityItems.filter(item => item.kind === kind)) {
      const title = mode === 'mediaTypes' ? activityTypes[kind].label
        : mode === 'genres' ? row.genre : mode === 'platforms' ? row.platform
          : kind === 'music' ? (mode === 'artists' ? 'The Signals' : 'After Hours') : null;
      if (!title) continue;
      const group = groups.get(title) || { title, group: title.toLowerCase(), kind, minutes: 0, count: 0, rows: [] };
      group.minutes += row.minutes;
      group.count++;
      group.rows.push(row.key);
      groups.set(title, group);
    }
    return [kind, [...groups.values()]];
  })),
]));

export default function StatisticsPreview() {
  const { media } = useLocalSearchParams();
  const [selected, setSelected] = useState(activityKinds.includes(media) ? [media] : []);
  const kinds = selected.length ? selected : activityKinds;
  const totalMinutes = kinds.reduce((total, kind) => total + activityTypes[kind].minutes, 0);
  const previewModel = {
    ...model,
    mediaTypes: { selected, options: activityKinds.map(kind => ({ value: kind, label: activityTypes[kind].label })) },
    summary: { ...model.summary, totalMinutes, totalHours: totalMinutes / 60 },
    rangeDays: 30,
    insights: { ...insights, types: { ...ratingTypes, ...activityTypes } },
    rankings: { ...rankings, available: activityKinds,
      totals: Object.fromEntries(activityKinds.map(kind => [kind, activityTypes[kind].minutes])),
      interestModes: { mediaTypes: 'Media Types', genres: 'Genres', platforms: 'Platforms', artists: 'Artists', albums: 'Albums' },
      interests: activityGroups, contributorRows: Object.fromEntries(activityItems.map(row => [row.key, row])),
    },
  };
  const sheet = ({ open, title, subtitle, onClose, onDismissed, back, children, preserveScroll, snapPoints }) => (
    <AdaptivePresentationSheet
      isPresented={open} onDismiss={onClose} onClose={onClose} onDismissed={onDismissed}
      title={title} subtitle={subtitle} back={back} snapPoints={snapPoints}
      containerColor={statisticsPalette.background} titleColor={statisticsPalette.text}
      subtitleColor={statisticsPalette.textMuted}>
      <SheetBodyScrollView testID="stats-ranking-scroll" navigation={preserveScroll} back={back}
        contentContainerStyle={{ paddingHorizontal: 16, paddingBottom: 16, gap: 12 }}>
        {children}
      </SheetBodyScrollView>
    </AdaptivePresentationSheet>
  );
  return <PreviewFrame>
    <Screen chrome={false}>
      <StatisticsView
        model={previewModel}
        onChangeMediaTypes={setSelected}
        ToolbarMenu={StatisticsMenu}
        palette={statisticsPalette}
        labels={{ title: 'Statistics', subtitle: 'Statistics insight preview' }}
        sections={['summary']}
        title="Statistics"
        subtitle="Statistics insight preview"
        renderRankingSheet={sheet}
        onSelectHighlight={() => {}} />
    </Screen>
  </PreviewFrame>;
}
