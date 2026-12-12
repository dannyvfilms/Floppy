import React, { useEffect, useState } from 'react';
import { SettingsHomeView } from '../../../frontend/pages/SettingsHomeScreenView';
import { actionIcons } from '../../../frontend/ui/actionIcons';
import { homeFromPayload } from '../data/settingsTransport';
import SettingsLoadState from './SettingsLoadState';
import { useSettingsPalettes } from './settingsPalettes';
import { useSettingsResource } from './useSettingsResource';

export const surface = {
  id: 'SET-HOME',
  title: 'Home screen row editor',
  where: 'Settings home screen sections, rows, filters, sorts and chips',
  status: 'in_progress',
  note: 'Same editor component as the web page. Rows load from /api/v1/user/home-screen/ and save through PUT on the same route, which validates with save_home_screen_configuration like the web form. List suggestions load from /api/v1/user/home-screen/lists/ and each media type\'s filter fields are fetched in the background from /filter-fields/ (the web page fetches them when a row menu opens). Rows reorder by their handle in one global order.',
};

function withFilterFields(mediaTypes, mediaType, fields) {
  return mediaTypes.map(entry => (entry.media_type === mediaType
    ? { ...entry, filter_fields: fields }
    : entry));
}

function HomeForm({ transport, payload }) {
  const { settingsPalette, buttonPalette } = useSettingsPalettes();
  const [model, setModel] = useState(() => homeFromPayload(payload));
  const [values, setValues] = useState(model.values);

  useEffect(() => {
    let active = true;
    (async () => {
      for (const entry of model.mediaTypes) {
        if (!active) return;
        try {
          const response = await transport.loadHomeFilterFields({ mediaType: entry.media_type });
          if (!active) return;
          const fields = response?.filter_fields || [];
          setValues(current => ({ ...current, mediaTypes: withFilterFields(current.mediaTypes, entry.media_type, fields) }));
        } catch {
          // A media type without filter fields still edits its other row options.
        }
      }
    })();
    return () => { active = false; };
  }, [model, transport]);

  async function save({ values: submitted }) {
    const response = await transport.saveHomeScreen(submitted);
    const next = homeFromPayload(response);
    setModel(next);
    setValues(next.values);
  }

  return <SettingsHomeView
    dragIcon={actionIcons.grip}
    heading={false}
    rows={values.rows}
    mediaTypes={values.mediaTypes}
    searchLists={async (mediaType, query) => (await transport.searchHomeLists({ q: query, mediaType }))?.results || []}
    mediaTypeChipStyles={model.mediaTypeChipStyles}
    showMediaTypeHeaders={values.showMediaTypeHeaders}
    mediaTypeChipsEnabled={values.mediaTypeChipsEnabled}
    mediaTypeChipStyle={values.mediaTypeChipStyle}
    onChange={setValues}
    onSave={save}
    palette={{
      ...settingsPalette,
      // The chosen menu option sits on accentStrong, so it takes that colour's text.
      accentText: buttonPalette.primary.text,
      panel: settingsPalette.surfaceStrong,
      rowBackground: settingsPalette.surface,
      editorBackground: settingsPalette.surface,
      surfaceHover: settingsPalette.surfaceMuted,
      pageBackground: settingsPalette.background || settingsPalette.surface,
    }}
    buttonPalette={buttonPalette}
  />;
}

export default function HomeSettingsSlot() {
  const resource = useSettingsResource(async transport => ({ payload: await transport.loadHomeScreen() }));
  if (resource.state !== 'ready') {
    return <SettingsLoadState state={resource.state} message={resource.message} onRetry={resource.reload} />;
  }
  return <HomeForm transport={resource.transport} payload={resource.data.payload} />;
}
