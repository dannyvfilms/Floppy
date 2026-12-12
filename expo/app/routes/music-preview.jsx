import React, { useState } from 'react';
import { useLocalSearchParams } from 'expo-router';
import { PreviewFrame } from '../components/PreviewFrame';
import { renderBrowseSheet } from '../components/AdaptivePresentationSheet';
import { Screen } from '../components/Screen';
import { Button } from '../../../frontend/ui/Button';
import { DetailHistoryDialog } from '../../../frontend/ui/DetailChildren';
import { DateEntryModal, ManageEpisodesModal, NotesModal, ReleasePickerModal, SheetModal, TrackingModal } from '../components/MusicParts';
import { palette } from '../theme';

const episodes = [{ id: 1, title: 'First light', episodeNumber: '1', duration: '24:00', published: '2026-11-30' },
  { id: 2, title: 'Night sky', episodeNumber: '2', duration: '18:00' }];
const releases = [{ id: 'a', title: 'Original release', detail: '2020 · 12 tracks' },
  { id: 'b', title: 'Deluxe edition', detail: '2024 · 16 tracks' }];

export default function MusicPreview({ scene }) {
  const { example = scene } = useLocalSearchParams();
  const [open, setOpen] = useState(true);
  const [date, setDate] = useState('2026-11-30');
  const onClose = () => setOpen(false);
  const common = { open, onClose };
  const title = 'The Quiet Orbit';
  return <PreviewFrame>
    <Screen chrome={false}>
      <Button label="Open" onPress={() => setOpen(true)} />
      {example === 'episodes' ? <ManageEpisodesModal {...common} showTitle={title}
        state={{ episodes }} onSave={onClose} onDelete={onClose} /> :
        example === 'notes' ? <NotesModal {...common} title="Notes" subtitle={title}
          value="Listen again on the train." onSave={onClose} /> :
        example === 'date' ? <DateEntryModal {...common} title="Add listen" subtitle={title}
          value={date} onChange={setDate} onConfirm={onClose} /> :
        example === 'track' ? <TrackingModal {...common} title={title} subtitle="Album"
          status="Completed" score={8} notes="A favourite." onSave={onClose} /> :
        example === 'history' ? <DetailHistoryDialog renderSheet={renderBrowseSheet} {...common} title="Activity history" palette={palette}
          rows={[{ dateLabel: 'Nov 30, 2026', actionLabel: 'Completed', score: 8, note: 'A favourite.' }]} /> :
        example === 'confirm' ? <SheetModal {...common} title="Delete listen?" message="This removes the selected listen.">
          <Button label="Cancel" onPress={onClose} /><Button label="Delete listen" tone="danger-solid" onPress={onClose} />
        </SheetModal> :
        <ReleasePickerModal {...common} title={title} state={{ releases, selectedId: 'a' }} onSelect={onClose} />}
    </Screen>
  </PreviewFrame>;
}
