import React, { useState } from 'react';
import { useLocalSearchParams } from 'expo-router';
import { PreviewFrame } from '../components/PreviewFrame';
import { Screen } from '../components/Screen';
import { renderBrowseSheet } from '../components/AdaptivePresentationSheet';
import { renderNumberWheel } from '../surfaces/TrackDatePanels';
import { palette } from '../theme';
import { Button } from '../../../frontend/ui/Button';
import { RatingCriteriaSheet } from '../../../frontend/ui/RatingCriteriaSheet';
import { RatingScaleEditor } from '../../../frontend/ui/RatingScaleEditor';

const scale = { id: 1, name: 'Film score', tiers: 2,
  criteria: ['Story', 'Acting', 'Sound', 'Cinematography'].map((name, i) =>
    ({ id: i + 1, name, weight: i < 2 ? 1 : 2, min: 0, max: 10 })) };
const initial = { 'criterion:1': '8', 'criterion:2': '7', 'criterion:3': '9' };

export default function RatingPreview({ scene }) {
  const { example = scene } = useLocalSearchParams();
  const [open, setOpen] = useState(true);
  const [draft, setDraft] = useState(scale);
  const [values, setValues] = useState(initial);
  const onClose = () => setOpen(false);
  const common = { open, palette, onClose, renderSheet: renderBrowseSheet, renderWheel: renderNumberWheel };
  return <PreviewFrame>
    <Screen chrome={false}>
      <Button label="Open ratings" onPress={() => setOpen(true)} />
      {example === 'scale' ? <RatingScaleEditor {...common} draft={draft} onChange={setDraft}
        onSave={onClose} onDelete={onClose} /> :
        <RatingCriteriaSheet {...common} scale={scale} values={values}
          onChange={(key, value) => setValues(current => ({ ...current, [key]: value }))}
          onCancel={() => { setValues(initial); onClose(); }} />}
    </Screen>
  </PreviewFrame>;
}
