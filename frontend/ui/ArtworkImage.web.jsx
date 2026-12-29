import { uiLabels } from './uiText';
import React, { useState } from 'react';
import { StyleSheet } from 'react-native';
import { missingArtwork } from './missingArtwork';
import { themePalette } from './themePalette';

const DEFAULT_PALETTE = themePalette(['placeholder'], {
  staleBackground: 'rgba(245, 158, 11, 0.15)',
  staleBorder: 'rgba(245, 158, 11, 0.3)',
  staleText: '#fde68a',
});

const DEFAULT_LABELS = uiLabels({
  unavailable: 'Artwork unavailable',
  stale: 'Artwork may be out of date',
});

const VIDEO_FALLBACK_WIDTH = 120;

function artworkSources(src, fallback) {
  return [src, fallback].filter(Boolean);
}

function rootStyle(style) {
  return {
    position: 'relative',
    overflow: 'hidden',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    ...(StyleSheet.flatten(style) || {}),
  };
}

/** Browser artwork presentation: the same fallback chain and state contract as
 * the native component, as a real image that artwork-loading.js can promote.
 * A failed image is handled here alone: `data-artwork-state` tells
 * image-fallback.js to leave it, or both would answer the same failure.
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
  className,
  resizeMode = 'cover',
  missingFit = resizeMode,
  palette = {},
  labels = {},
  children,
}) {
  const colors = { ...DEFAULT_PALETTE, ...palette };
  const copy = { ...DEFAULT_LABELS, ...labels };
  const sources = artworkSources(src, fallback);
  // The state belongs to these sources, so new ones start over in the same render. An effect would run after an image
  // that loads at once, and lose its result.
  const key = sources.join(' ');
  const fresh = { key, attempt: 0, status: sources.length ? 'loading' : 'unavailable' };
  const [saved, setSaved] = useState(fresh);
  const { attempt, status } = saved.key === key ? saved : fresh;
  const uri = sources[attempt] || null;

  function tryNext() {
    setSaved(attempt + 1 < sources.length ? { key, attempt: attempt + 1, status: 'loading' } : { key, attempt, status: 'unavailable' });
  }

  function handleLoad(event) {
    const width = event.currentTarget?.naturalWidth;
    if (fallbackOnSmall && attempt === 0 && sources.length > 1 && width === VIDEO_FALLBACK_WIDTH) tryNext();
    else setSaved({ key, attempt, status: 'loaded' });
  }

  return <span className={className} style={{ ...rootStyle(style), backgroundColor: colors.placeholder }}>
    {uri && status !== 'unavailable' ? <img src={uri} alt={title || ''} loading={loading} decoding={decoding}
      className={variant === 'media-card' ? 'media-card-poster' : undefined}
      data-media-artwork="" data-image-source={source} data-artwork-state={status}
      style={{
        position: 'absolute',
        top: 0,
        right: 0,
        bottom: 0,
        left: 0,
        width: '100%',
        height: '100%',
        objectFit: resizeMode === 'contain' ? 'contain' : 'cover',
      }}
      onLoad={handleLoad} onError={tryNext} /> : null}
    {/* No words in the frame, as on native: cards and rows print their own title. */}
    {status === 'unavailable' ? <svg role="img" aria-label={title || copy.unavailable} data-artwork-state="unavailable"
      viewBox={missingArtwork.icon.viewBox} preserveAspectRatio={`xMidYMid ${missingFit === 'contain' ? 'meet' : 'slice'}`}
      fill={missingArtwork.color} style={{ position: 'absolute', top: 0, left: 0, width: '100%', height: '100%' }}>
      {missingArtwork.icon.children.map(({ tag: Tag, attrs }, index) => <Tag key={index} {...attrs} />)}
    </svg> : null}
    {stale ? <span style={{
      position: 'absolute', left: 6, bottom: 6, borderWidth: 1, borderRadius: 4,
      paddingLeft: 4, paddingRight: 4, paddingTop: 2, paddingBottom: 2,
      backgroundColor: colors.staleBackground, borderColor: colors.staleBorder,
      color: colors.staleText, fontSize: 9, fontWeight: 600,
    }}>{copy.stale}</span> : null}
    {children}
  </span>;
}
