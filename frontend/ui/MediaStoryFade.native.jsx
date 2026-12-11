import React, { useId } from 'react';
import { StyleSheet, View } from 'react-native';
import MaskedView from '@react-native-masked-view/masked-view';
import Svg, { Defs, LinearGradient, Rect, Stop } from 'react-native-svg';

// Alpha-masked gradient fade (the DetailBackdrop.native pattern): the mask
// gradient is black-with-alpha so the solid themed view behind it keeps the
// app's actual background colour, dynamic colours included. direction
// 'left'/'right' fades from that side, 'top' fades downward.
const LEFT_STOPS = [[0, 0.97], [0.5, 0.82], [0.68, 0.62], [0.85, 0.28], [1, 0]];
const TOP_STOPS = [[0, 0.9], [0.55, 0.45], [1, 0]];

export function MediaStoryFade({ direction = 'left', color, style, strength = 1 }) {
  const id = useId().replace(/[:]/g, '');
  const stops = direction === 'top' ? TOP_STOPS : LEFT_STOPS;
  const horizontal = direction !== 'top';
  const x1 = horizontal && direction === 'right' ? '1' : '0';
  const x2 = horizontal && direction === 'right' ? '0' : horizontal ? '1' : '0';
  const mask = <Svg style={StyleSheet.absoluteFill} width="100%" height="100%"
    viewBox="0 0 100 100" preserveAspectRatio="none">
    <Defs>
      <LinearGradient id={id} x1={x1} y1="0" x2={x2} y2={horizontal ? '0' : '1'}>
        {stops.map(([offset, alpha]) => (
          <Stop key={offset} offset={offset} stopColor="black" stopOpacity={alpha * strength} />
        ))}
      </LinearGradient>
    </Defs>
    <Rect x="0" y="0" width="100" height="100" fill={`url(#${id})`} />
  </Svg>;
  return <View pointerEvents="none" accessible={false} style={style}>
    <MaskedView style={StyleSheet.absoluteFill} maskElement={mask}>
      <View style={[StyleSheet.absoluteFill, { backgroundColor: color }]} />
    </MaskedView>
  </View>;
}
