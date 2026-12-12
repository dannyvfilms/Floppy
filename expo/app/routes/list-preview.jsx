import { PreviewFrame } from '../components/PreviewFrame';
import React from 'react';
import ListDetailScreen from '../screens/ListDetailScreen';
import { listSummaryFromPayload } from '../data/listTransportCore';

// Review-only route (EXPO_PUBLIC_LIST_PREVIEW=1): the real ListDetailScreen
// on fixture data without a signed-in session, so the header actions, the
// information button/FAB and the List Information panel can be captured in
// a browser export or Expo Go. The fixture goes through the same payload
// mapping as server data, and a stub transport answers the detail/tiers
// reads with empty items.
const payload = {
  id: 7,
  name: 'Weekend Watchlist',
  description: 'Films and shows for slow Sundays, plus a few recommendations from friends.',
  visibility: 'public',
  allow_recommendations: true,
  owner: { id: 1, username: 'smoke' },
  collaborators: [{ id: 2, username: 'collab' }],
  viewers: [],
  items_count: 4,
  completed_count: 1,
  completion_percent: 25,
  media_type_breakdown: [
    { value: 'movie', label: 'Movie', count: 2, percent: 50, color: '#6366f1' },
    { value: 'tv', label: 'TV Show', count: 1, percent: 25, color: '#a855f7' },
    { value: 'anime', label: 'Anime', count: 1, percent: 25, color: '#ec4899' },
  ],
  items: [],
  is_smart: false,
  tags: [],
  tiers: { definitions: [], placements: [] },
};

async function fixtureRequest(path) {
  if (String(path).includes('/tiers')) return { tiers: payload.tiers };
  return payload;
}

export default function ListPreview() {
  return <PreviewFrame active="lists">
    <ListDetailScreen
      params={{
        list: listSummaryFromPayload(payload, 'smoke'),
        listTransport: { request: fixtureRequest },
      }}
      onBack={() => {}}
      navigate={() => {}} />
  </PreviewFrame>;
}
