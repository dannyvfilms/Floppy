import React from 'react';
import { ToolbarMenu } from './StatisticsToolbar';
import { RECOMMENDATION_SOURCES } from './recommendationSources';

// The same header dropdown Related Titles uses. iOS passes its Liquid Glass `Menu`.
export function RecommendationSourceMenu({ sources = RECOMMENDATION_SOURCES, selected, onSelect,
  label, closeLabel = 'Close', palette, Menu = ToolbarMenu }) {
  const current = sources.find(source => source.value === selected) || sources[0];
  return <Menu id="recommendation-source" label={current.label}
    accessibilityLabel={`${label}: ${current.label}`} compact align="end"
    items={sources.map(source => ({
      value: source.value, label: source.label, checked: source.value === current.value,
      onPress: () => onSelect(source.value),
    }))}
    closeLabel={closeLabel} palette={palette} />;
}
