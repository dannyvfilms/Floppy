import React, { useId } from 'react';
import { Image, StyleSheet, View } from 'react-native';
import MaskedView from '@react-native-masked-view/masked-view';
import Svg, { Defs, LinearGradient, Rect, Stop } from 'react-native-svg';
import { ART_FALL, ART_FEATHER, frameFall } from './storyBackdropStops';

// Native form of StoryBackdrop.web: CSS masks become MaskedViews, so dynamic
// page colours show through. As in DetailBackdrop.native, every mask covers the
// whole frame and only the Image is positioned, with gradients in frame
// coordinates: iOS does not honour the position of a wrapper inside a mask.
function Mask({ id, stops, from, to, width, height, children }) {
  const gradient = <Svg width={width} height={height}>
    <Defs>
      <LinearGradient id={id} gradientUnits="userSpaceOnUse" x1={from[0]} y1={from[1]} x2={to[0]} y2={to[1]}>
        {stops.map(([offset, alpha]) => (
          <Stop key={offset} offset={offset} stopColor="black" stopOpacity={alpha} />
        ))}
      </LinearGradient>
    </Defs>
    <Rect width={width} height={height} fill={`url(#${id})`} />
  </Svg>;
  return <MaskedView style={StyleSheet.absoluteFill} maskElement={gradient}>
    {children}
  </MaskedView>;
}

export function StoryBackdrop({ source, style, width, height, art, feather, topFade }) {
  const id = useId().replace(/[:]/g, '');
  const left = width - art.width;
  const image = <Image source={{ uri: source }} resizeMode="cover" accessible={false}
    style={{ position: 'absolute', top: 0, left, width: art.width, height: art.height }} />;
  const fall = <Mask id={`${id}-fall`} stops={ART_FALL} from={[0, 0]} to={[0, art.height]}
    width={width} height={height}>{image}</Mask>;
  return <View pointerEvents="none" accessible={false} style={style}>
    <Mask id={`${id}-frame`} stops={frameFall(topFade / height)} from={[0, 0]} to={[0, height]}
      width={width} height={height}>
      <Image source={{ uri: source }} blurRadius={56} resizeMode="cover" accessible={false}
        style={[StyleSheet.absoluteFill, { opacity: 0.6, transform: [{ scale: 1.15 }] }]} />
      {feather ? <Mask id={`${id}-feather`} stops={ART_FEATHER} from={[left, 0]} to={[width, 0]}
        width={width} height={height}>{fall}</Mask> : fall}
    </Mask>
  </View>;
}
