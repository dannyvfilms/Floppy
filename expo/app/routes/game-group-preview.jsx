import React from 'react';
import PeopleScreen from '../screens/PeopleScreen';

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

const profile = {
  kind: 'franchise',
  source: 'igdb',
  groupId: '1021',
  entity: {
    kind: 'franchise',
    source: 'igdb',
    id: '1021',
    name: 'Grand Theft Auto',
    slug: 'grand-theft-auto',
    sourceUrl: '',
    source_url: '',
    gamesCount: 3,
    libraryCount: 2,
    catalogueAvailable: true,
    catalogue_available: true,
    hero: {
      name: 'Grand Theft Auto',
      logoUrl: 'https://placehold.co/400x400/312e81/fff?text=GTA',
      description: '',
      founded: '',
      mediaLabel: 'Games',
      titleCount: 3,
      developedCount: null,
      publishedCount: null,
      sourceLabel: 'IGDB',
      websiteUrl: '',
    },
  },
  counts: [{ label: '3 games' }, { label: '2 in your library' }],
  titlesTotal: 3,
  titlesNextPage: null,
  titles: [
    credit('201', 'Grand Theft Auto III', 2001, 'https://placehold.co/264x352/312e81/fff?text=GTA+III', 'Completed'),
    credit('202', 'Grand Theft Auto: Vice City', 2002, 'https://placehold.co/264x352/831843/fff?text=Vice+City', 'In progress'),
    credit('203', 'Grand Theft Auto: San Andreas', 2004, 'https://placehold.co/264x352/14532d/fff?text=San+Andreas', null),
  ],
};

export default function GameGroupPreview() {
  return <PeopleScreen
    params={{
      identity: { kind: 'franchise', source: 'igdb', groupId: '1021' },
      profile,
    }}
    onBack={() => {}}
    navigate={() => {}} />;
}
