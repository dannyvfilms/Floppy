import React, { useState } from 'react';
import { CardPreview } from '../../../frontend/settings/CardPreview';
import { mediaCardPalette } from '../theme';
import { SettingsCardsView } from '../../../frontend/pages/SettingsCardsView';
import { cardsFromPayload } from '../data/settingsTransport';
import { renderSelectRowPicker } from './SelectRowPicker';
import SettingsLoadState from './SettingsLoadState';
import SettingsSaveBar from './SettingsSaveBar';
import { useSettingsPalettes } from './settingsPalettes';
import { useSettingsResource } from './useSettingsResource';

export const surface = {
  id: 'SET-CARDS',
  title: 'Media card layout editor',
  where: 'Settings media cards per-type line selection, order and preview',
  status: 'in_progress',
  note: 'The editor catalog (users.card_metadata.editor_catalog), the resolved per-type profiles and the touch-action toggle load from /api/v1/user/cards/ and save through PUT on the same route, which parses profiles with the same function the web form uses. Loading, signed-out and error-with-retry states are real. Browser and device runtime interaction were not exercised.',
};

const previewLabels = { altTitle: 'Show alternative title', nextEpisode: 'Jump to next episode', noStatus: 'No Status', rate: 'Rate', close: 'Close', open: 'Open' };

function CardsForm({ transport, payload, onOpenPreferences }) {
  const { settingsPalette } = useSettingsPalettes();
  const [model, setModel] = useState(() => cardsFromPayload(payload));
  const [values, setValues] = useState(model.values);
  const [savedValues, setSavedValues] = useState(model.values);

  async function save({ values: submitted }) {
    const response = await transport.saveCards(submitted);
    const next = cardsFromPayload(response);
    setModel(next);
    setValues(next.values);
    setSavedValues(next.values);
  }

  const loadCard = (type, profile) => transport.previewCard({ type, saved: { [type]: profile } }).then(response => response?.card);

  return <SettingsCardsView
    catalog={model.catalog}
    saved={values.saved}
    initialSaved={savedValues.saved}
    initialTouchActions={savedValues.touchActions}
    touchActions={values.touchActions}
    availabilityProviders={model.availabilityProviders}
    availability={values.availability}
    initialAvailability={savedValues.availability}
    onChange={setValues}
    onSave={save}
    palette={settingsPalette}
    preferencesLink={onOpenPreferences ? { onPress: onOpenPreferences } : undefined}
    renderPicker={renderSelectRowPicker}
    SaveBar={SettingsSaveBar}
    renderPreview={props => <CardPreview {...props} loadCard={loadCard}
      cardProps={{ labels: previewLabels, palette: mediaCardPalette, width: 176 }} />}
  />;
}

export default function CardsSettingsSlot({ onOpenPreferences }) {
  const resource = useSettingsResource(transport => transport.loadCards());
  if (resource.state !== 'ready') {
    return <SettingsLoadState state={resource.state} message={resource.message} onRetry={resource.reload} />;
  }
  return <CardsForm transport={resource.transport} payload={resource.data} onOpenPreferences={onOpenPreferences} />;
}
