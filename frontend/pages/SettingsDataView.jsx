import React from 'react';
import { View } from 'react-native';
import { ExportHistoryCard, ExportOtherSitesCard, ExportScheduleCard, ScheduledExportsCard } from '../settings/DataSettings';
import { GroupedRow, RowGroup } from '../ui/GroupedRows';
import { SettingsPage } from './SettingsView';
import { t } from '../settings/copy.js';

export const settingsDataCopy = { title: 'Exports', copy: '' };

// Download now, schedules, history, other formats and the way to the RSS feed.
export function SettingsDataView({
  schedule = {},
  sites = {},
  scheduled = {},
  history = {},
  onOpenRss,
  heading = true,
  palette = {},
  labels = {},
}) {
  const copy = { ...settingsDataCopy, title: t(settingsDataCopy.title), ...(labels || {}) };
  return <View><SettingsPage title={copy.title} copy={copy.copy} palette={palette} heading={heading}>
    <ExportScheduleCard {...schedule} palette={palette} />
    <ScheduledExportsCard {...scheduled} palette={palette} />
    <ExportHistoryCard {...history} palette={palette} />
    <ExportOtherSitesCard {...sites} palette={palette} />
    <RowGroup palette={palette}>
      <GroupedRow label={t('RSS feeds')} chevron palette={palette} onPress={onOpenRss} />
    </RowGroup>
  </SettingsPage></View>;
}
