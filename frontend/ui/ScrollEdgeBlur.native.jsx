import React, { useEffect, useId, useState } from 'react';
import { AccessibilityInfo, Platform, StyleSheet, View } from 'react-native';
import { BlurView } from 'expo-blur';
import Svg, { Defs, LinearGradient, Rect, Stop } from 'react-native-svg';

function Fade({ color, stops }) {
  const id = `scroll-edge-${useId().replace(/[^a-zA-Z0-9]/g, '')}`;
  return <Svg width="100%" height="100%" viewBox="0 0 1 1" preserveAspectRatio="none" style={StyleSheet.absoluteFill}>
    <Defs>
      <LinearGradient id={id} x1="0" y1="0" x2="0" y2="1">
        {stops.map((opacity, index) => <Stop key={index} offset={`${(index * 100) / (stops.length - 1)}%`}
          stopColor={color} stopOpacity={opacity} />)}
      </LinearGradient>
    </Defs>
    <Rect x="0" y="0" width="1" height="1" fill={`url(#${id})`} />
  </Svg>;
}

// Each blur layer as [how far down it reaches, strength]. The lowest edge is
// barely there and the strength builds toward the top. A gradient mask would be
// smoother still, but iOS drops a blur effect that is wrapped in a mask.
const LAYERS = [[1, 0.4], [0.95, 0.7], [0.9, 1], [0.85, 1.4], [0.8, 1.9], [0.74, 2.4], [0.68, 3], [0.61, 3.6], [0.53, 4]];

// The soft edge under a floating search bar: content blurs and tints as it
// scrolls up behind the bar and is untouched below it. Only native views move,
// so scrolling costs no JavaScript.
//
// Only iOS blurs. Android keeps the tint: its blur has to be told which view
// tree to sample (BlurTargetView), and its only floating search is over Media
// Details artwork. Web blurs in ScrollEdgeBlur.web.jsx.
export function ScrollEdgeBlur({ style, color }) {
  const ios = Platform.OS === 'ios';
  const [reduced, setReduced] = useState(false);
  useEffect(() => {
    if (!ios) return undefined;
    AccessibilityInfo.isReduceTransparencyEnabled().then(setReduced).catch(() => {});
    const subscription = AccessibilityInfo.addEventListener('reduceTransparencyChanged', setReduced);
    return () => subscription.remove();
  }, [ios]);
  const blur = ios && !reduced;
  return <View pointerEvents="none" accessibilityElementsHidden style={style}>
    {blur ? LAYERS.map(([reach, intensity]) => <BlurView key={reach} intensity={intensity} tint="default"
      style={{ position: 'absolute', top: 0, left: 0, right: 0, height: `${reach * 100}%` }} />) : null}
    <Fade color={color} stops={reduced ? [1, 0.97, 0.9, 0.5, 0] : blur ? [0.4, 0.28, 0.18, 0.08, 0] : [0.8, 0.72, 0.53, 0.22, 0]} />
  </View>;
}
