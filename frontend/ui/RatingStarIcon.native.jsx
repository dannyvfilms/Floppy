import React from 'react';
import { Text } from 'react-native';

// Native text does not inherit a parent View's colour, so a themed caller passes its star colours.
export function RatingStarIcon(lit, size = 20, colors) {
  return <Text style={{ fontSize: size, lineHeight: size, color: lit ? colors?.lit || '#facc15' : colors?.unlit || '#4b5563' }}>★</Text>;
}
