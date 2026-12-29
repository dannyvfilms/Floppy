import { uiText } from '../ui/uiText';
import React from 'react';
import { View } from 'react-native';
import {
  CacheManagementCard,
  ImageCacheCard,
  LogsCard,
  ServerPortCard,
} from '../settings/AdvancedSettings';
import { SettingsPage } from './SettingsView';

export const settingsAdvancedCopy = {
  title: uiText('Advanced'),
  copy: '',
};

// Advanced administration cards in the server page order. Permission-gated
// actions receive their isSuperuser/canManage flags from the adapter.
export function SettingsAdvancedView({
  logs = {},
  imageCache = {},
  cacheManagement = {},
  serverPort = {},
  content = null,
  heading = true,
  palette = {},
  labels = {},
  icons = {},
}) {
  const copy = { ...settingsAdvancedCopy, ...(labels || {}) };
  return <View><SettingsPage title={copy.title} copy={copy.copy} palette={palette} heading={heading}>
    {content || <>
    <LogsCard {...logs} palette={palette} labels={labels.logs || labels} icons={icons} />
    <ImageCacheCard {...imageCache} palette={palette} labels={labels.imageCache || labels} icons={icons} />
    <CacheManagementCard {...cacheManagement} palette={palette} labels={labels.cache || labels} icons={icons} />
    <ServerPortCard {...serverPort} palette={palette} labels={labels.serverPort || labels} icons={icons} />
    </>}
  </SettingsPage></View>;
}
