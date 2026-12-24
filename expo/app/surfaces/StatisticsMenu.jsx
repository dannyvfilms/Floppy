import React from 'react';
import { ToolbarMenu } from '../../../frontend/ui/StatisticsToolbar';

// Android and Expo web use the shared anchored dropdown. Liquid Glass is system-provided on iOS.
export default function StatisticsMenu(props) {
  return <ToolbarMenu {...props} />;
}

// Android and Expo web keep the controls in the screen because they have no iOS system rail.
export function useStatisticsRail() { return null; }
