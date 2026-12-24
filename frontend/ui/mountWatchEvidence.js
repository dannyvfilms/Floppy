import { createElement } from 'react';
import { mountRoot } from '../settings/root';
import { WatchEvidence } from './ActivityTimeline';

const palette = {
  text: 'var(--color-text)',
  textSecondary: 'var(--color-text-secondary)',
  textMuted: 'var(--color-text-muted)',
};

export function mountWatchEvidence(host, props) {
  return mountRoot(host, createElement(WatchEvidence, { ...props, palette }));
}
