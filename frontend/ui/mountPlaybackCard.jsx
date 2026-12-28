import React from 'react';
import { mountRoot } from '../settings/root';
import { installPlaybackRefresh } from './playbackRefresh.web.mjs';
import { PlaybackCardTheme } from './PlaybackTheme.web';

export function mountPlaybackCard(host, props) {
  installPlaybackRefresh();
  return mountRoot(host, <PlaybackCardTheme host={host} props={props} />);
}
