import { uiText } from '../ui/uiText';
import React from 'react';
import { View } from 'react-native';
import { CardsEditor } from '../settings/CardsEditor';
import { SettingsPage } from './SettingsView';

export const settingsCardsCopy = {
  title: uiText('Media Cards'),
  copy: '',
};

// Card configuration and live preview for every media type. The adapter owns
// the editor catalog, saved profiles and persistence intent.
export function SettingsCardsView({
  catalog = [],
  saved = {},
  initialSaved,
  initialTouchActions = false,
  active,
  touchActions = false,
  collectionBadge = false,
  initialCollectionBadge,
  onChange,
  onSave,
  validate,
  labels = {},
  content = null,
  heading = true,
  palette = {},
  disabled = false,
  renderPreview,
  renderPicker,
  onTypeChange,
  preferencesLink,
  SaveBar,
}) {
  const copy = { ...settingsCardsCopy, ...(labels || {}) };
  return <View><SettingsPage title={copy.title} copy={copy.copy} palette={palette} heading={heading}>
    {content || <>
    <CardsEditor catalog={catalog} saved={saved} initialSaved={initialSaved}
      initialTouchActions={initialTouchActions} active={active}
      touchActions={touchActions} collectionBadge={collectionBadge} initialCollectionBadge={initialCollectionBadge} onChange={onChange} onSave={onSave} validate={validate}
      labels={labels} palette={palette} disabled={disabled} renderPreview={renderPreview}
      renderPicker={renderPicker} onTypeChange={onTypeChange} preferencesLink={preferencesLink} SaveBar={SaveBar} />
    </>}
  </SettingsPage></View>;
}
