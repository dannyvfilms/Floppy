import React from 'react';
import PeopleScreen from '../screens/PeopleScreen';
import { PreviewFrame } from '../components/PreviewFrame';

// Review-only route (EXPO_PUBLIC_GAME_GROUP_PREVIEW=1): the real People
// screen in its franchise identity on a fixture in the API contract shape,
// so the catalogue page can be captured in a browser export or Expo Go
// without a signed-in session. The fixture mirrors
// `game_group_contract` (src/app/game_group_views.py) field for field.
const card = (mediaId, title, year, image, status) => ({
  cardKey: `game-igdb-${mediaId}`,
  identity: { mediaType: 'game', source: 'igdb', mediaId },
  mediaType: 'game',
  shape: 'poster',
  href: `/details/igdb/game/${mediaId}/x`,
  image: { src: image, fallback: '', source: 'primary' },
  title,
  altTitle: null,
  statusChip: status ? { kind: 'status', status, hideOnMobile: false } : null,
  cornerChips: [],
  titleLinks: [],
  progressBar: null,
  lines: [{ join: 'plain', parts: [{ text: String(year) }] }],
  rating: null,
  ratingEditable: false,
  actions: null,
  readOnly: false,
  trackedProgress: null,
  maxProgress: null,
});

const credit = (mediaId, title, year, image, status) => ({
  id: `game:${mediaId}`,
  title,
  mediaType: 'game',
  mediaTypeLabel: 'Game',
  source: 'igdb',
  mediaId,
  year,
  role: '',
  imageUrl: image,
  href: `/details/igdb/game/${mediaId}/x`,
  watched: !!status,
  watchedRuntimeLabel: '',
  voteAverage: null,
  card: card(mediaId, title, year, image, status),
});

const labels = {
  games: 'Games',
  noTitles: 'No games found.',
  catalogueUnavailable: 'The full catalogue is unavailable right now; showing the games in your library for this group.',
  source: 'Source',
  showMore: 'Show more',
  showLess: 'Show less',
};

const filterBar = {
  filters: { sort: 'release', direction: 'asc', fields: { library: 'all' } },
  options: {
    filters: true,
    statuses: false,
    mediaTypes: [],
    sorts: [{ value: 'release', label: 'Release date' }, { value: 'title', label: 'Title' }],
    views: [],
    ranges: [],
    sections: [{
      key: 'library', label: 'Library', state: 'library', type: 'single',
      options: [{ value: 'all', label: 'All games' }, { value: 'collected', label: 'In your library' }],
      clearValue: 'all', searchable: false,
    }],
  },
  labels: {
    filters: 'Filters', all: 'All', sort: 'Sort', direction: 'Direction',
    ascending: 'ascending', descending: 'descending', clear: 'Clear',
    clearAll: 'Clear all filters', any: 'Any', close: 'Close', library: 'Library',
  },
};

const allTitles = [
  credit('201', 'Grand Theft Auto III', 2001, 'https://placehold.co/264x352/312e81/fff.png?text=GTA+III', 'Completed'),
  credit('202', 'Grand Theft Auto: Vice City', 2002, 'https://placehold.co/264x352/831843/fff.png?text=Vice+City', 'In progress'),
  credit('203', 'Grand Theft Auto: San Andreas', 2004, 'https://placehold.co/264x352/14532d/fff.png?text=San+Andreas', null),
];

function fixtureProfile(scene) {
  const fallback = scene === 'fallback';
  const titles = fallback ? allTitles.filter(entry => entry.watched) : allTitles;
  return {
    kind: 'franchise',
    source: 'igdb',
    groupId: '1021',
    entity: {
      kind: 'franchise',
      source: 'igdb',
      id: '1021',
      name: 'Grand Theft Auto',
      slug: 'grand-theft-auto',
      sourceUrl: 'https://www.igdb.com/franchises/grand-theft-auto',
      source_url: 'https://www.igdb.com/franchises/grand-theft-auto',
      gamesCount: 3,
      libraryCount: 2,
      catalogueAvailable: !fallback,
      catalogue_available: !fallback,
      providerError: fallback ? 'IGDB is not configured.' : '',
      hero: {
        name: 'Grand Theft Auto',
        logoUrl: '',
        description: '',
        founded: '',
        eyebrow: 'Franchise · IGDB',
        mediaLabel: 'Games',
        titleCount: 3,
        developedCount: null,
        publishedCount: null,
        sourceLabel: 'IGDB',
        websiteUrl: 'https://www.igdb.com/franchises/grand-theft-auto',
        websiteLabel: 'View on IGDB',
      },
    },
    catalogueAvailable: !fallback,
    counts: [{ label: '3 games' }, { label: '2 in your library' }],
    labels: fallback
      ? { ...labels, noTitles: 'No games from this group are in your library yet.' }
      : labels,
    filterBar,
    sort: 'release_asc',
    libraryOnly: false,
    resultsLabel: `${titles.length} ${titles.length === 1 ? 'game' : 'games'}`,
    titlesTotal: titles.length,
    titlesNextPage: null,
    titles,
  };
}

export default function GameGroupPreview({ scene = '1' }) {
  return <PreviewFrame>
    <PeopleScreen
      params={{
        identity: { kind: 'franchise', source: 'igdb', groupId: '1021' },
        profile: fixtureProfile(scene),
      }}
      onBack={() => {}}
      navigate={() => {}} />
  </PreviewFrame>;
}
