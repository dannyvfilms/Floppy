import { renderSelectRowPicker } from '../surfaces/SelectRowPicker';
import { renderBrowseSheet } from '../components/AdaptivePresentationSheet';
import React, { useState } from 'react';
import { PreviewFrame } from '../components/PreviewFrame';
import { Screen } from '../components/Screen';
import { useLocalSearchParams } from 'expo-router';
import { Button } from '../../../frontend/ui/Button';
import { CollectionCopyDialog } from '../../../frontend/ui/CollectionCopies';
import { ListForm } from '../../../frontend/ui/ListFormView';
import { ListInformationModal } from '../../../frontend/ui/ListInformation';
import { ProgressDialog } from '../../../frontend/ui/ProgressDialog';
import { palette, progressDetailPalette } from '../theme';

const list = {
  name: 'Weekend picks', description: 'Films and shows for slow Sundays.', visibility: 'public',
  publicSlug: 'weekend-picks', urlPrefix: '/lists/', tags: ['slow sundays', 'film'],
  members: [
    { id: 'sam', name: 'Sam', handle: '@sam', role: 'owner' },
    { id: 'mina', name: 'Mina', handle: '@mina', role: 'collaborator' },
    { id: 'joao', name: 'Joao', handle: '@joao', role: 'viewer' },
  ],
};
const progress = {
  runKey: 'run-1',
  summary: { total: 4, watched: 1, left: 3, percent: 25 },
  seasons: [{ number: 1, title: 'Season 1', watched: 1, total: 4, percent: 25,
    episodes: ['Arrival', 'First light', 'Orbit', 'Return'].map((title, index) =>
      ({ title, number: index + 1, state: index ? 'unwatched' : 'watched' })) }],
};
const fields = [{ name: 'location', label: 'Location', type: 'text' },
  { name: 'notes', label: 'Notes', type: 'text' }];
const copies = [
  { id: 'copy-1', label: 'Blu-ray', format: 'Blu-ray', resolution: '1080p',
    episodes: [{ id: 'ep-1', label: 'S01E01 · Arrival', resolution: '1080p' },
      { id: 'ep-2', label: 'S01E02 · First light', resolution: 'Missing' }] },
  { id: 'copy-2', label: 'Streaming rip', format: 'Digital', resolution: '720p' },
];

// Local fixtures only. Reopen after dismissing to inspect sheet state again.
export default function BrowsePreview({ scene }) {
  const { example = scene } = useLocalSearchParams();
  const [open, setOpen] = useState(true);
  const [values, setValues] = useState({ location: 'Shelf 4' });
  const [cancelling, setCancelling] = useState(false);
  const onClose = () => setOpen(false);
  const dialog = { renderSheet: renderBrowseSheet, onClose, palette };
  return <PreviewFrame>
    <Screen chrome={false}>
      {!open ? <Button label="Open sheet" onPress={() => setOpen(true)} /> :
        example === 'progress' ? <ProgressDialog {...dialog} title="The Quiet Orbit" palette={progressDetailPalette}
          model={progress} cancelling={cancelling}
          onCancelRewatch={() => { setCancelling(true); setTimeout(() => setCancelling(false), 1500); }} /> :
        example === 'copy' ? <CollectionCopyDialog {...dialog} visible item={{ title: 'The Quiet Orbit', mediaTypeLabel: 'TV Show', format: 'Blu-ray' }}
          copies={copies} fields={fields} values={values} canMutate onSave={onClose}
          onChange={(key, value) => setValues(current => ({ ...current, [key]: value }))} /> :
        example === 'edit' ? <ListForm {...dialog} renderSelectPicker={renderSelectRowPicker} mode="edit" list={list}
          tagSuggestions={['rainy day', 'short']} collaboratorSuggestions={[{ id: 'priya', name: 'Priya' }]}
          canDelete onSubmit={onClose} onDelete={onClose} /> :
        <ListInformationModal {...dialog} open description={list.description} itemsCount={4}
          completedCount={1} completionPercent={25} owner="Sam" collaborators={['Mina', 'João', 'Priya']} viewersCount={3} visibilityLabel="Public"
          mediaTypes={[{ value: 'movie', label: 'Movies', count: 3, percent: 75 },
            { value: 'tv', label: 'TV shows', count: 1, percent: 25, color: palette.success }]} />}
    </Screen>
  </PreviewFrame>;
}
