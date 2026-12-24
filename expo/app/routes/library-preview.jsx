import { Screen } from '../components/Screen';
import { PreviewFrame } from '../components/PreviewFrame';
import React, { useState } from 'react';
import { Text } from 'react-native';
import LibraryGrid from '../surfaces/LibraryGrid';
import { mediaRowsFromPayload } from '../data/libraryTransportCore';
import { palette } from '../theme';

// Review-only route (EXPO_PUBLIC_LIBRARY_PREVIEW=1): the real LibraryGrid
// with the quick progress changer shown, without a signed-in session, so the
// library cards can be captured in a browser export or Expo Go (#1601).
// Fixture rows only; taps do not write (there is no session to write with).
const FIXTURE = [
  {
    id: 11, status: 'In progress', progress: 3, episodes_left: 7, progress_unit: 'episodes',
    item: {
      media_type: 'tv', library_media_type: 'tv', source: 'tmdb', media_id: '1399',
      title: 'The Quiet Orbit', image: null, release_datetime: '2024-01-01',
    },
  },
  {
    id: 12, status: 'In progress', progress: 1, episodes_left: 1, progress_unit: 'episodes',
    item: {
      media_type: 'season', library_media_type: 'season', source: 'tmdb', media_id: '1399',
      season_number: 2, title: 'The Quiet Orbit', image: null, release_datetime: '2024-01-01',
    },
  },
  {
    id: 13, status: 'Completed', progress: 2, episodes_left: 0, progress_unit: 'episodes',
    item: {
      media_type: 'season', library_media_type: 'season', source: 'tmdb', media_id: '1399',
      season_number: 1, title: 'The Quiet Orbit', image: null, release_datetime: '2023-01-01',
    },
  },
  {
    id: 14, status: 'Planning', progress: 0, episodes_left: 8, progress_unit: 'episodes',
    item: {
      media_type: 'tv', library_media_type: 'tv', source: 'tmdb', media_id: '456',
      title: 'Harbour Lights', image: null, release_datetime: '2025-01-01',
    },
  },
];

export default function LibraryPreview() {
  const [rows] = useState(() => mediaRowsFromPayload({ results: FIXTURE }));
  return <PreviewFrame active="library">
    <Screen chrome={false} renderScroll={scrollProps => <LibraryGrid
      rows={rows} showProgress scrollProps={scrollProps}
      header={<Text style={{ color: palette.textMuted, marginBottom: 8 }}>Library preview: quick progress buttons</Text>} />} />
  </PreviewFrame>;
}
