import React, { useId, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import MaskedView from '@react-native-masked-view/masked-view';
import Svg, { Defs, LinearGradient, Rect, Stop } from 'react-native-svg';
import { Image } from 'react-native';

// Media Story backdrop (native): one blurred full-bleed layer under a sharp
// layer, both dissolved by alpha masks (nested MaskedViews, the
// DetailBackdrop.native pattern) — never page-colour overlays. The sharp
// layer fades left into its own blurred copy and downward into it.
const CONTAINER_V = [[0, 0], [0.09, 1], [0.64, 1], [0.97, 0]];
const CONTAINER_H = [[0, 0], [0.05, 1], [0.93, 1], [1, 0]];
const SHARP_V = [[0, 1], [0.42, 1], [0.97, 0]];
const SHARP_H_WIDE = [[0, 0], [0.26, 1], [1, 1]];
const SHARP_H_NARROW = [[0, 0.92], [0.1, 1], [1, 1]];

function Mask({ id, stops, horizontal, width, height, children, style }) {
  const gradient = <Svg width={width} height={height} viewBox="0 0 100 100" preserveAspectRatio="none">
    <Defs>
      <LinearGradient id={id} x1="0" y1="0" x2={horizontal ? '1' : '0'} y2={horizontal ? '0' : '1'}>
        {stops.map(([offset, alpha]) => (
          <Stop key={offset} offset={offset} stopColor="black" stopOpacity={alpha} />
        ))}
      </LinearGradient>
    </Defs>
    <Rect x="0" y="0" width="100" height="100" fill={`url(#${id})`} />
  </Svg>;
  return <MaskedView style={style || StyleSheet.absoluteFill} maskElement={gradient}>
    {children}
  </MaskedView>;
}

export function StoryBackdrop({ source, style, width, height, sharpHeight, sharpRight, sharpWidth }) {
  const [aspect, setAspect] = useState(16 / 9);
  const baseId = useId().replace(/[:]/g, '');
  const resolvedSharpWidth = sharpWidth
    ?? (sharpRight ? Math.min(width, Math.round(sharpHeight * aspect)) : width);
  const sharpBoxHeight = sharpRight
    ? sharpHeight
    : Math.min(sharpHeight, Math.round(width / aspect));
  return <View pointerEvents="none" accessible={false} style={style}>
    <Mask id={`${baseId}-cv`} stops={CONTAINER_V} width={width} height={height}>
      <Image source={{ uri: source }} blurRadius={56} resizeMode="cover" accessible={false}
        onLoad={event => {
          const size = event.nativeEvent?.source;
          if (size?.width && size?.height) setAspect(size.width / size.height);
        }}
        style={[StyleSheet.absoluteFill, { transform: [{ scale: 1.18 }] }]} />
      <Mask id={`${baseId}-sh`} stops={sharpRight ? SHARP_H_WIDE : SHARP_H_NARROW} horizontal
        width={resolvedSharpWidth} height={sharpBoxHeight}
        style={{
          position: 'absolute', top: 0,
          ...(sharpRight ? { right: 0 } : { left: 0 }),
          width: resolvedSharpWidth, height: sharpBoxHeight,
        }}>
        <Mask id={`${baseId}-sv`} stops={SHARP_V} width={resolvedSharpWidth} height={sharpBoxHeight}>
          <Image source={{ uri: source }} resizeMode="cover" accessible={false}
            style={StyleSheet.absoluteFill} />
        </Mask>
      </Mask>
    </Mask>
  </View>;
}
