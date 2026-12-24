import React from 'react';
import { mountRoot } from './root';
import { BackupStatus } from './BackupStatus';
import { themePalette } from '../ui/themePalette';

// Theme values are resolved by the browser; the universal component only
// receives concrete presentation tokens.
const palette = themePalette(['text', 'textSecondary', 'textMuted', 'surfaceStrong', 'warning'], {
  fontFamily: 'inherit',
  monoFontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace',
});

export function mountBackupStatus(host, props) {
  return mountRoot(host, <BackupStatus sections={props} palette={palette} />);
}
