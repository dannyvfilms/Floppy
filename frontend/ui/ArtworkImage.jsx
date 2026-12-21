import { uiLabels } from './uiText';
import React, { useEffect, useState } from 'react';
import { Image, StyleSheet, Text, View } from 'react-native';
import { Icon } from './Icon';

const DEFAULT_PALETTE = {
  placeholder: '#3f3f46',
  textMuted: '#a1a1aa',
  staleBackground: 'rgba(245, 158, 11, 0.15)',
  staleBorder: 'rgba(245, 158, 11, 0.3)',
  staleText: '#fde68a',
};

const DEFAULT_LABELS = uiLabels({
  loading: 'Loading artwork',
  unavailable: 'Artwork unavailable',
  stale: 'Artwork may be out of date',
});

// The web's missing-artwork picture (IMG_NONE), which image-fallback.js swaps in
// for a blank or failed image. Drawn here so native shows the same thing.
const NO_ARTWORK_ICON = {
  viewBox: '0 0 32 32',
  root: { fill: 'currentColor', stroke: 'none' },
  children: [{ tag: 'path', children: [], attrs: { d: 'M27.5,5H4.5A1.5,1.5,0,0,0,3,6.5v19A1.5,1.5,0,0,0,4.5,27h23A1.5,1.5,0,0,0,29,25.5V6.5A1.5,1.5,0,0,0,27.5,5ZM26,18.5l-4.794-5.23a.994.994,0,0,0-1.444-.031l-5.348,5.347L19.828,24H17l-4.793-4.793a1,1,0,0,0-1.414,0L6,24V8H26Zm-17.9-6a2.4,2.4,0,1,1,2.4,2.4A2.4,2.4,0,0,1,8.1,12.5Z' } }],
};

function artworkSources(src, fallback) {
  return [src, fallback].filter(Boolean);
}

/** Shared poster/backdrop image with its fallback chain, loading and error
 * states, provenance label and optional stale marker. Browser observers,
 * session warmth and error hooks stay in the web implementation.
 */
export function ArtworkImage({
  src,
  fallback,
  title,
  source = 'primary',
  variant = 'media-card',
  loading = 'lazy',
  decoding = 'sync',
  fallbackOnSmall = false,
  stale = false,
  style,
  resizeMode = 'cover',
  // How the missing-artwork picture fills the frame: like the image, unless a
  // surface says otherwise (the web contains it on video cards).
  missingFit = resizeMode,
  palette = {},
  labels = {},
  children,
  // A platform image with the same props as React Native's Image (`source`,
  // `resizeMode`, `onLoad` with `nativeEvent.source.width`, `onError`). Native
  // passes a cached image; the default is React Native's Image.
  imageComponent: ImageComponent = Image,
}) {
  const colors = { ...DEFAULT_PALETTE, ...palette };
  const copy = { ...DEFAULT_LABELS, ...labels };
  const sources = artworkSources(src, fallback);
  const [attempt, setAttempt] = useState(0);
  const [status, setStatus] = useState(sources.length ? 'loading' : 'unavailable');

  useEffect(() => {
    setAttempt(0);
    setStatus(sources.length ? 'loading' : 'unavailable');
  }, [src, fallback]);

  const [frame, setFrame] = useState(null);
  const uri = sources[attempt] || null;

  function handleLoad(event) {
    const width = event?.nativeEvent?.source?.width;
    if (fallbackOnSmall && attempt === 0 && sources.length > 1 && width === 120) {
      setAttempt(1);
      setStatus('loading');
      return;
    }
    setStatus('loaded');
  }

  function handleError() {
    if (attempt + 1 < sources.length) {
      setAttempt(attempt + 1);
      setStatus('loading');
      return;
    }
    setStatus('unavailable');
  }

  // No words in the frame: cards and rows print their own title, and a second
  // copy here sat on top of it.
  const missing = status === 'unavailable';
  const iconSize = frame
    ? Math[missingFit === 'contain' ? 'min' : 'max'](frame.width, frame.height)
    : 0;

  return <View style={[styles.root, style, { backgroundColor: colors.placeholder }]}>
    {uri && status !== 'unavailable' ? <ImageComponent source={{ uri }} style={StyleSheet.absoluteFill} resizeMode={resizeMode}
      accessible={false} accessibilityElementsHidden importantForAccessibility="no-hide-descendants"
      onLoad={handleLoad} onError={handleError} /> : null}
    {missing ? <View accessible accessibilityRole="image" accessibilityLabel={title || copy.unavailable}
      accessibilityHint={copy.unavailable} pointerEvents="none"
      // Measured here, not on the root, so a card with artwork renders no extra time.
      style={styles.missing} onLayout={event => setFrame(event.nativeEvent.layout)}>
      {iconSize ? <Icon spec={NO_ARTWORK_ICON} color="#b5b5b5" size={iconSize} /> : null}
    </View> : null}
    {stale ? <View style={[styles.stale, { backgroundColor: colors.staleBackground, borderColor: colors.staleBorder }]}>
      <Text style={[styles.staleText, { color: colors.staleText }]}>{copy.stale}</Text>
    </View> : null}
    {children}
  </View>;
}

const styles = StyleSheet.create({
  root: { overflow: 'hidden', alignItems: 'center', justifyContent: 'center' },
  missing: { position: 'absolute', left: 0, right: 0, top: 0, bottom: 0,
    alignItems: 'center', justifyContent: 'center' },
  stale: {
    position: 'absolute',
    left: 6,
    bottom: 6,
    borderWidth: 1,
    borderRadius: 4,
    paddingHorizontal: 4,
    paddingVertical: 2,
  },
  staleText: { fontSize: 9, fontWeight: '600' },
});
