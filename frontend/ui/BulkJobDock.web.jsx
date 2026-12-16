import { uiText } from './uiText';
import React from 'react';

export function BulkJobDock({ children, label = uiText('Bulk jobs') }) {
  return <div className="ui-dock" role="group" aria-live="polite" aria-label={label}>
    {children}
  </div>;
}
