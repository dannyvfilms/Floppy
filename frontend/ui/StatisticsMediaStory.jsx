import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Animated, Image, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { SHELF_CARD_WIDTHS } from './HomeShelves';
import { MediaCard } from './MediaCard';
import { Rail } from './Rail';
import { StatisticsSectionHeading } from './StatisticsRankings';
import { StoryBackdrop } from './DetailBackdrop';

// The one card of the Statistics rows (top cards, Highlights, Your Media Story),
// so their size, gap, label and outline cannot drift apart.
export const CARD_GAP = 12;

export function statisticsCardWidth(model, rowWidth) {
  return Math.min(model.highlightCardWidth || SHELF_CARD_WIDTHS.default, (rowWidth - CARD_GAP) / 2);
}

// `onOpen` replaces opening the title, for rows where a tap selects the card.
export function HighlightCard({ item, palette, onSelectHighlight, onOpen, highlighted, width,
  testID = 'stats-highlight-card' }) {
  const open = onOpen || (item.href && onSelectHighlight ? () => onSelectHighlight(item) : undefined);
  const subtitle = [item.metric, item.subtitle].filter(Boolean);
  const card = {
    shape: 'poster',
    mediaType: item.mediaType,
    image: { src: item.image, source: 'primary' },
    href: item.href,
    title: item.title,
    wrapTitle: true,
    recommend: !item.href,
    subtitleAlways: true,
    highlighted,
    lines: subtitle.length ? [{
      clamp: true, dormant: true, parts: subtitle.map(text => ({ text })),
      tooltip: subtitle.join(' · '),
    }] : [],
    cornerChips: [{ kind: 'text', position: 'top-left', text: item.label }],
  };
  return <View testID={testID} style={{ width }}>
    <MediaCard model={card} variant="grid" width={width} readOnly
      palette={{ ...palette, card: palette.surface }} onOpen={open} />
  </View>;
}

const DEFAULT_LABELS = {
  title: 'Your Media Story',
  copy: 'Patterns in what held your attention over time.',
  emptyPeriod: 'No activity',
  showPeriod: 'Show story for',
};

function duration(minutes) {
  const total = Math.round(minutes || 0);
  const hours = Math.floor(total / 60);
  const rest = total % 60;
  return hours ? `${hours}h ${String(rest).padStart(2, '0')}min` : `${rest}min`;
}

function amountLabel(obs) {
  const amount = obs.amount || {};
  if (amount.mode === 'count' && amount.amount) {
    const count = Math.round(amount.amount).toLocaleString();
    const unit = amount.unit === 'plays' && amount.count === 1 ? 'play' : amount.unit;
    return `${count} ${unit}`;
  }
  if (amount.minutes > 0) return duration(amount.minutes);
  if (amount.count > 0) return `${Math.round(amount.count).toLocaleString()} ${amount.unit || ''}`.trim();
  return '';
}

function scopeObservations(story, selectedTypes) {
  const byScope = story?.byScope || {};
  if (selectedTypes.length === 1 && byScope[selectedTypes[0]]) {
    return byScope[selectedTypes[0]];
  }
  const all = byScope.all || [];
  if (!selectedTypes.length) return all;
  // Several types selected: the all-media story, kept to periods that
  // involve one of them (the rest read as empty, in place).
  return all.map(obs => (obs.empty || (obs.mediaTypes || []).some(kind => selectedTypes.includes(kind))
    ? obs
    : { ...obs, empty: true, representative: null, headline: obs.headline, subtitle: obs.subtitle }));
}

// The concept headline sets the period in page text colour and the
// observation phrase after it in the link accent.
function headlineParts(headline) {
  const text = String(headline || '');
  const at = text.indexOf(': ');
  return at >= 0
    ? { prefix: text.slice(0, at), rest: text.slice(at + 2) }
    : { prefix: text, rest: '' };
}

// The backdrop comes from the resolved landscape/backdrop, never the
// portrait poster (its top crop is the giant-lettering failure). Music,
// podcast and video art is already wide or square own-art, so it may serve.
function backdropSrcFor(representative) {
  if (!representative) return '';
  if (representative.landscape) return representative.landscape;
  return ['music', 'podcast', 'video'].includes(representative.kind)
    ? representative.image || ''
    : '';
}

function highestScoreIndex(observations) {
  let best = -1;
  let bestScore = -Infinity;
  observations.forEach((obs, index) => {
    if (!obs.empty && (obs.score || 0) > bestScore) {
      best = index;
      bestScore = obs.score || 0;
    }
  });
  return best >= 0 ? best : 0;
}

export function StatisticsMediaStory({ model = {}, labels = {}, palette }) {
  const copy = { ...DEFAULT_LABELS, ...labels };
  const story = model.mediaStory || {};
  const selectedTypes = model.mediaTypes?.selected || [];
  const observations = useMemo(
    () => scopeObservations(story, selectedTypes),
    [story, selectedTypes],
  );
  const scopeKey = `${selectedTypes.join(',')}|${story.periods?.[0]?.id || ''}|${observations.length}`;
  const [selectedIndex, setSelectedIndex] = useState(() => highestScoreIndex(observations));
  const [rowWidth, setRowWidth] = useState(0);
  const { width } = useWindowDimensions();
  const cardWidth = statisticsCardWidth(model, rowWidth || Math.max(width - 32, 1));

  useEffect(() => {
    setSelectedIndex(highestScoreIndex(observations));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scopeKey]);

  const [headlineHeight, setHeadlineHeight] = useState(0);
  // Shape of each loaded backdrop, so a narrow screen can fit its width.
  const [aspects, setAspects] = useState({});
  // Distance from the section to each side of the window, so the artwork can
  // run under a side rail as Media Details does.
  const [edges, setEdges] = useState(null);
  const rootRef = useRef(null);
  const measureEdges = () => rootRef.current?.measureInWindow?.((x, y, measured) => {
    const next = { left: Math.round(x), right: Math.round(width - x - measured) };
    setEdges(prev => (prev?.left === next.left && prev?.right === next.right ? prev : next));
  });

  // Artwork crossfade: the previous backdrop stays mounted underneath while
  // the new one fades in, so switching periods never flashes an empty frame.
  const [backdropState, setBackdropState] = useState({ src: '', prev: null });
  const backdropFade = useRef(new Animated.Value(1)).current;
  const textFade = useRef(new Animated.Value(1)).current;
  const firstSelection = useRef(true);
  const featuredSrcNow = backdropSrcFor(observations[selectedIndex]?.representative);
  useEffect(() => {
    if (featuredSrcNow) {
      Image.getSize(featuredSrcNow, (imageWidth, imageHeight) => {
        if (imageWidth && imageHeight) {
          setAspects(prev => ({ ...prev, [featuredSrcNow]: imageWidth / imageHeight }));
        }
      }, () => {});
    }
    setBackdropState(prev => (prev.src === featuredSrcNow
      ? prev
      : { src: featuredSrcNow, prev: prev.src || null }));
    if (featuredSrcNow) {
      backdropFade.setValue(0);
      Animated.timing(backdropFade, {
        toValue: 1, duration: 380, useNativeDriver: true,
      }).start(({ finished }) => {
        if (finished) setBackdropState(prev => (prev.prev ? { ...prev, prev: null } : prev));
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [featuredSrcNow]);
  useEffect(() => {
    if (firstSelection.current) {
      firstSelection.current = false;
      return;
    }
    textFade.setValue(0);
    Animated.timing(textFade, {
      toValue: 1, duration: 220, useNativeDriver: true,
    }).start();
  }, [selectedIndex, scopeKey, textFade]);

  if (!observations.length || !observations.some(obs => !obs.empty)) return null;
  const selected = observations[Math.min(selectedIndex, observations.length - 1)] || observations[0];
  const representative = selected.representative || null;
  const featuredSrc = backdropSrcFor(representative);
  const wide = width >= 640;
  // The artwork has its own space under the section heading, bled to the screen
  // edges. Wide: a box on the right with the headline beside it. Narrow: a
  // full-width box the headline overlaps only where the art has mostly
  // dissolved.
  // Reach the window edge on each side. A large distance means something
  // permanent sits beside the page (the web sidebar), so stop at the gutter.
  const gutter = wide ? 32 : 16;
  const reach = side => (edges?.[side] >= 0 && edges[side] <= 140 ? edges[side] : gutter);
  const bleedLeft = reach('left');
  const bleedRight = reach('right');
  const sectionWidth = rowWidth || Math.max(width - 32, 1);
  const frameWidth = sectionWidth + bleedLeft + bleedRight;
  // Narrow boxes follow the artwork's own shape so its whole width shows. Very
  // wide art is cropped a little rather than left as a thin strip.
  const artFor = src => {
    const height = wide
      ? Math.round(Math.min(460, Math.max(340, sectionWidth * 0.37)))
      : Math.round(frameWidth * Math.min(0.62, Math.max(0.42, 1 / (aspects[src] || 16 / 9))));
    return { height, width: wide ? Math.round(Math.min(height * 16 / 9, frameWidth * 0.66)) : frameWidth };
  };
  const shownSrc = backdropState.src || featuredSrc;
  const artHeight = artFor(shownSrc).height;
  const artworkSpacer = !wide && featuredSrc ? Math.round(artHeight * 0.72) : 0;
  const headlineMinHeight = wide ? Math.max(artHeight - 120, 180) : 0;
  const cardsHeight = Math.round(cardWidth * 1.5);
  const frameHeight = Math.max(artHeight, artworkSpacer
    + (headlineHeight || headlineMinHeight || 120) + Math.round(cardsHeight * 0.7));
  // The headline shrinks toward one line in its column; a long one wraps to a
  // second line at a readable size instead of being cut off.
  const headlineText = selected.headline || '';
  const headlineAvail = sectionWidth * (wide ? 0.54 : 1);
  const headlineSize = Math.max(
    wide ? 24 : 20,
    Math.min(wide ? 42 : 28, headlineAvail / Math.max(headlineText.length * 0.56, 1)),
  );

  const renderCard = item => {
    const index = item.periodIndex;
    const rep = item.representative || item.contributors?.[0] || {};
    const card = item.empty
      ? { title: copy.emptyPeriod, label: item.periodLabel }
      : {
        mediaType: rep.kind,
        image: rep.image,
        href: rep.href,
        title: rep.title,
        metric: amountLabel(item),
        label: item.periodLabel,
      };
    return <HighlightCard testID="stats-media-story-card" item={card} palette={palette}
      width={cardWidth} highlighted={index === selectedIndex}
      onOpen={() => setSelectedIndex(index)} />;
  };

  // A page-coloured glow keeps the words readable over bright artwork without
  // laying a panel (and its edges) over the picture.
  const halo = featuredSrc ? {
    textShadowColor: palette.background || '#18181b',
    textShadowOffset: { width: 0, height: 0 }, textShadowRadius: 14,
  } : null;
  const backdropStyle = [styles.backdropWrap, {
    top: 0, left: -bleedLeft, width: frameWidth, height: frameHeight,
  }];
  const backdropProps = src => ({
    source: src, width: frameWidth, height: frameHeight, art: artFor(src), feather: wide,
  });
  return <View ref={rootRef} testID="stats-media-story" onLayout={event => {
    setRowWidth(event.nativeEvent.layout.width);
    measureEdges();
  }}>
    <StatisticsSectionHeading testID="stats-media-story-heading" title={copy.title}
      subtitle={copy.copy} palette={palette} />
    <View style={styles.stage}>
      {featuredSrc ? (
        <View testID="stats-media-story-artwork" pointerEvents="none" style={backdropStyle}>
          {backdropState.prev ? (
            <StoryBackdrop key={`prev-${backdropState.prev}`}
              style={StyleSheet.absoluteFill} {...backdropProps(backdropState.prev)} />
          ) : null}
          <Animated.View style={[StyleSheet.absoluteFill, { opacity: backdropFade }]}>
            <StoryBackdrop key={shownSrc}
              style={StyleSheet.absoluteFill} {...backdropProps(shownSrc)} />
          </Animated.View>
        </View>
      ) : null}
      {artworkSpacer ? <View style={{ height: artworkSpacer }} /> : null}
      <Animated.View onLayout={event => setHeadlineHeight(event.nativeEvent.layout.height)}
        style={[styles.headlineBlock, {
          minHeight: headlineMinHeight,
          maxWidth: wide ? '54%' : '100%',
          opacity: textFade,
        }]}>
        <Text testID="stats-media-story-headline" accessibilityRole="header"
          numberOfLines={2}
          style={[styles.headline, halo, { color: palette.text, fontSize: headlineSize, lineHeight: Math.round(headlineSize * 1.15) }]}>
          {headlineParts(selected.headline).prefix}
          {headlineParts(selected.headline).rest ? (
            <Text style={{ color: palette.link }}>: {headlineParts(selected.headline).rest}</Text>
          ) : null}
        </Text>
        {selected.subtitle ? <Text testID="stats-media-story-subtitle"
          style={[styles.subtitle, halo, { color: palette.textSecondary || palette.textMuted }]}>{selected.subtitle}</Text> : null}
      </Animated.View>
      <Rail key={scopeKey} testID="stats-media-story-rail" accessibilityLabel={copy.title}
        items={observations.map(obs => ({ ...obs, id: `${obs.periodId}-${obs.periodIndex}` }))}
        itemWidth={cardWidth} itemGap={CARD_GAP} endPadding={0}
        initialScrollIndex={highestScoreIndex(observations)}
        palette={palette} renderItem={renderCard} />
    </View>
  </View>;
}

const styles = StyleSheet.create({
  stage: { position: 'relative' },
  backdropWrap: { position: 'absolute', overflow: 'hidden' },
  headlineBlock: { gap: 8, justifyContent: 'center', paddingBottom: 20 },
  headline: { fontWeight: '700' },
  subtitle: { fontSize: 15, lineHeight: 22 },
});
