import React, { useState } from 'react';
import { ScrollView, Text } from 'react-native';
import { RatingSheet } from '../../../frontend/ui/RatingSheet';
import { AlbumMergePicker, ArtistPage } from '../../../frontend/ui/MusicParts';
import { renderBrowseSheet } from '../components/AdaptivePresentationSheet';
import { mediaCardPalette, palette } from '../theme';

// Review-only route: the real shared ArtistPage and AlbumMergePicker with
// fixture data (no sign-in, no transport), so the merge presentation can be
// captured in a browser export or Expo Go. The preview plan below is copied
// from the API plan shape; nothing here merges anything.
const album = (id, releaseType, year) => ({
  id,
  albumId: id,
  title: 'Joy as an Act of Resistance',
  image: '',
  releaseType,
  year,
  plays: null,
  score: null,
  status: null,
  lines: [],
});
const artist = {
  id: 1,
  name: 'Idles',
  image: '',
  type: 'Group',
  origin: 'United Kingdom',
  formed: '2009',
  bio: '',
  genres: ['post-punk'],
  status: 'Completed',
  score: 8,
  musicbrainz: { rating: null, votes: null },
  totalPlays: 12,
  firstListened: '2024-01-01',
  lastListened: '2024-02-01',
  collection: { albums: 1, totalAlbums: 2, tracks: 3, totalTracks: 6 },
  relations: { members: [], alsoIn: [] },
  totalReleases: 2,
  canMergeAlbums: true,
  discography: [
    {
      label: 'Album', primary: 'Album', count: 1, nextOffset: null,
      albums: [album(1, 'Album', '2019')],
    },
    {
      label: 'Unknown', primary: 'Unknown', count: 1, nextOffset: null,
      albums: [album(2, '', '')],
    },
  ],
};
const groups = [
  {
    title: 'Joy as an Act of Resistance',
    albums: [
      { ...album(1, 'Album', '2019'), trackCount: 3, releaseGroupId: 'aaaaaaaa-1111-1111-1111-111111111111' },
      { ...album(2, '', ''), trackCount: 3, releaseGroupId: '' },
    ],
  },
];
const plan = {
  eligible: true,
  blockedReasons: [],
  warnings: [],
  source: { title: 'Joy as an Act of Resistance', trackCount: 3 },
  survivor: { title: 'Joy as an Act of Resistance', trackCount: 3 },
  counts: { matchedTracks: 3, movedTracks: 0, sourceMusicEntries: 1, trackerConflicts: 1, releasePreferenceConflicts: 0 },
  viewer: { sourceListens: 4 },
};

export default function MusicMergePreview() {
  const [mergeOpen, setMergeOpen] = useState(false);
  const [sourceId, setSourceId] = useState(2);
  const [survivorId, setSurvivorId] = useState(1);
  const [showPlan, setShowPlan] = useState(false);
  return <ScrollView style={{ flex: 1, backgroundColor: palette.background }} contentContainerStyle={{ padding: 16, paddingTop: 48 }}>
    <Text style={{ color: palette.textMuted, marginBottom: 8 }}>Music merge preview (fixtures only)</Text>
    <ArtistPage
      artist={artist}
      palette={palette}
      cardPalette={mediaCardPalette}
      formatDate={value => String(value || '')}
      renderScore={() => null}
      renderProviderScore={() => null}
      onOpenAlbum={() => {}}
      onTrack={() => {}}
      onHistory={() => {}}
      onMergeAlbums={() => setMergeOpen(true)}
    />
    <RatingSheet renderSheet={renderBrowseSheet} open={mergeOpen} title="Merge albums" subtitle={artist.name} palette={palette}
      onClose={() => { setMergeOpen(false); setShowPlan(false); }} primaryLabel="Merge" primaryDisabled={!showPlan}
      onPrimary={() => { setMergeOpen(false); setShowPlan(false); }}>
      <AlbumMergePicker
        palette={palette}
        groups={groups}
        sourceId={sourceId}
        survivorId={survivorId}
        plan={showPlan ? plan : null}
        onPickSource={id => { setSourceId(id); setShowPlan(false); }}
        onPickSurvivor={id => { setSurvivorId(id); setShowPlan(false); }}
        onPreview={() => setShowPlan(true)} />
    </RatingSheet>
  </ScrollView>;
}
