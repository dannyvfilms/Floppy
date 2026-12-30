import React, { useEffect, useState } from 'react';
import { Linking, Platform } from 'react-native';
import { AboutController } from '../../../frontend/settings/AboutController';
import { readLocalSetting, writeLocalSetting } from '../data/localSettings';
import SettingsLoadState from './SettingsLoadState';
import { useSettingsPalettes } from './settingsPalettes';
import { useSettingsResource } from './useSettingsResource';
import { copyText, saveTextFile } from '../data/fileFlows';

export const surface = {
  id: 'SET-ABOUT',
  title: 'About',
  where: 'Settings about, release notes, resources, API specifications and licences',
  status: 'in_progress',
  note: 'Data: /api/v1/user/about/.',
};

const SEEN_KEY = 'seen_release';

const openUrl = url => { if (url) Linking.openURL(url).catch(() => {}); };
const link = url => ({ onPress: () => openUrl(url) });
const saveFile = async (spec, load) => saveTextFile({ name: spec.downloadName, text: await load() });

function AboutBody({ transport, payload, onNavigate }) {
  const { settingsPalette } = useSettingsPalettes();
  const [banner, setBanner] = useState(false);
  const releaseTag = payload.releaseTag || '';

  useEffect(() => {
    let active = true;
    readLocalSetting(SEEN_KEY).then(seen => {
      if (!active || !releaseTag) return;
      if (seen === null) writeLocalSetting(SEEN_KEY, releaseTag);
      else setBanner(seen !== releaseTag);
    });
    return () => { active = false; };
  }, [releaseTag]);

  const dismiss = () => {
    setBanner(false);
    writeLocalSetting(SEEN_KEY, releaseTag);
  };

  // Native has no browser install prompt or service worker, so neither is passed
  // a handler: the install group keeps its steps and guide, and there is no cache group.
  return <AboutController transport={transport} data={payload} palette={settingsPalette} link={link}
    heading={false} copyText={copyText} saveFile={saveFile}
    copyLabel={Platform.OS === 'web' ? 'Copy' : 'Share'} copiedLabel={Platform.OS === 'web' ? 'Copied!' : 'Shared'}
    install={{ platform: Platform.OS === 'web' ? 'desktop' : Platform.OS }}
    banner={banner ? { releaseTag, updated: 'Updated to {tag}', dismiss: 'Dismiss', onDismiss: dismiss } : null}
    onOpenUtilities={() => onNavigate?.('Utilities')} />;
}

export default function AboutSettingsSlot({ onNavigate }) {
  const resource = useSettingsResource(transport => transport.loadAbout());
  if (resource.state !== 'ready') {
    return <SettingsLoadState state={resource.state} message={resource.message} onRetry={resource.reload} />;
  }
  return <AboutBody transport={resource.transport} payload={resource.data} onNavigate={onNavigate} />;
}
