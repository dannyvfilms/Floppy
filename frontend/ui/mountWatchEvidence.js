import { createElement } from 'react';
import { mountRoot } from '../settings/root';
import { WatchEvidence } from './ActivityTimeline';
import { themePalette } from './themePalette';

const palette = themePalette(['text', 'textSecondary', 'textMuted']);

export function mountWatchEvidence(host, props) {
  return mountRoot(host, createElement(WatchEvidence, { ...props, palette }));
}
