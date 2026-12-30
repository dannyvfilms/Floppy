import { uiText } from '../ui/uiText';
import React from 'react';
import { View } from 'react-native';
import { HomeScreenEditor } from '../settings/HomeScreenEditor';
import { SettingsPage } from './SettingsView';

export const settingsHomeCopy = {
  title: uiText('Home Screen'),
  copy: uiText('These are the rows on the home screen, in order. Drag to reorder, click to edit.'),
};

// Page framing for the shared Home row editor. The browser keeps the Django
// settings shell and passes its mounted editor as `content`; the app renders the
// editor here with the values and transport its adapter owns.
export function SettingsHomeView({ labels = {}, content = null, heading = true, palette = {}, ...editor }) {
  const copy = { ...settingsHomeCopy, ...(labels || {}) };
  return <View><SettingsPage title={copy.title} copy={copy.copy} palette={palette} heading={heading}>
    {content || <HomeScreenEditor {...editor} palette={palette}
      labels={heading ? { ...labels, copy: '' } : labels} />}
  </SettingsPage></View>;
}
