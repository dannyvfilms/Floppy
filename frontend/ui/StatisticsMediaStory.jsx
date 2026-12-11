import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Animated, Pressable, ScrollView, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { MediaCard } from './MediaCard';
import { Rail } from './Rail';
import { MediaStoryFade } from './MediaStoryFade';
import { StatisticsSectionHeading } from './StatisticsRankings';
import { StoryBackdrop } from './StoryBackdrop';

const CARD_GAP = 12;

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
  const cardWidth = Math.min(
    model.highlightCardWidth || 176,
    (rowWidth || Math.max(width - 32, 0) - CARD_GAP) / 2 || 176,
  );

  useEffect(() => {
    setSelectedIndex(highestScoreIndex(observations));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scopeKey]);

  const [headlineHeight, setHeadlineHeight] = useState(0);

  // Artwork crossfade: the previous backdrop stays mounted underneath while
  // the new one fades in, so switching periods never flashes an empty frame.
  const [backdropState, setBackdropState] = useState({ src: '', prev: null });
  const backdropFade = useRef(new Animated.Value(1)).current;
  const textFade = useRef(new Animated.Value(1)).current;
  const firstSelection = useRef(true);
  const featuredSrcNow = backdropSrcFor(observations[selectedIndex]?.representative);
  useEffect(() => {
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
  // Backdrop frame (Media Details arrangements): the frame top is the
  // stage top, below the section header — no bleed into the section above.
  // Desktop frames the sharp artwork at the right half (left edge at the
  // Top Content / Top Interests division, ~50%); mobile carves a
  // recognizable artwork area above the headline, which then sits toward
  // its lower edge as it transitions into blur. The headline block's
  // bottom padding is the rail overlap, so the rail pulls up over padding
  // only — text is never covered and the frame's bottom (alpha-masked to
  // nothing) lands well inside the cards.
  const overlap = wide ? Math.round(cardWidth * 0.95) : 72;
  const sectionWidth = rowWidth || Math.max(width - 32, 1);
  const artworkSpacer = wide ? 0 : 132;
  const frameHeight = artworkSpacer + (headlineHeight || (wide ? 284 : 184));
  const frameWidth = sectionWidth + (wide ? 96 : 32);
  const sharpHeight = Math.round(wide
    ? frameHeight * 0.8
    : artworkSpacer + (headlineHeight || 184) * 0.45);
  const sharpWidth = wide ? Math.round(sectionWidth * 0.5) + 48 : undefined;
  // Hero title sizing adapted from StatisticsHero: the headline shrinks to
  // fit one line in its column at every width rather than wrapping (the
  // shortened copy templates keep the floor size readable).
  const headlineText = selected.headline || '';
  const headlineAvail = (rowWidth || Math.max(width - 32, 1)) * (wide ? 0.58 : 0.92);
  const headlineSize = Math.max(
    17,
    Math.min(wide ? 42 : 28, headlineAvail / Math.max(headlineText.length * 0.6, 1)),
  );

  const renderCard = item => {
    const index = item.periodIndex;
    const isSelected = index === selectedIndex;
    if (item.empty) {
      return <Pressable testID="stats-media-story-empty-card" accessibilityRole="button"
        accessibilityLabel={`${copy.showPeriod} ${item.periodLabel}`}
        onPress={() => setSelectedIndex(index)}>
        <View style={{ width: cardWidth }}>
          <View style={[styles.emptyCard, {
            aspectRatio: 2 / 3,
            backgroundColor: palette.surfaceMuted,
            borderColor: isSelected ? palette.link : 'transparent',
          }]}>
            <Text style={[styles.emptyCardText, { color: palette.textMuted }]}>{copy.emptyPeriod}</Text>
          </View>
          <Text numberOfLines={1} style={[styles.periodLabel, { color: palette.textMuted }]}>{item.periodLabel}</Text>
        </View>
      </Pressable>;
    }
    const rep = item.representative || item.contributors?.[0] || {};
    const amount = amountLabel(item);
    const card = {
      shape: 'poster',
      mediaType: rep.kind,
      image: { src: rep.image, source: 'primary' },
      href: rep.href,
      title: rep.title,
      wrapTitle: true,
      recommend: !rep.href,
      subtitleAlways: true,
      lines: amount ? [{
        clamp: true,
        dormant: true,
        parts: [{ text: amount }],
        tooltip: amount,
      }] : [],
    };
    return <View testID="stats-media-story-card" style={{ width: cardWidth }}>
      <View style={[styles.cardShell, isSelected && { borderColor: palette.link }]}>
        <MediaCard model={card} variant="grid" width={cardWidth} readOnly
          palette={{ ...palette, card: palette.surface }}
          onOpen={() => setSelectedIndex(index)} />
      </View>
      <Text testID="stats-media-story-period" numberOfLines={1}
        style={[styles.periodLabel, { color: palette.textMuted }]}>{item.periodLabel}</Text>
    </View>;
  };

  const pageBackground = palette.background || '#18181b';
  const backdropStyle = [styles.backdropWrap, {
    width: frameWidth, height: frameHeight, right: wide ? -48 : -16,
  }];
  const backdropProps = {
    width: frameWidth, height: frameHeight, sharpHeight, sharpRight: wide,
    sharpWidth, background: pageBackground,
  };
  return <View testID="stats-media-story" onLayout={event => setRowWidth(event.nativeEvent.layout.width)}>
    <StatisticsSectionHeading testID="stats-media-story-heading" title={copy.title}
      subtitle={copy.copy} palette={palette} />
    <View style={styles.stage}>
      {featuredSrc ? (
        <View testID="stats-media-story-artwork" pointerEvents="none" style={backdropStyle}>
          {backdropState.prev ? (
            <StoryBackdrop key={`prev-${backdropState.prev}`} source={backdropState.prev}
              style={StyleSheet.absoluteFill} {...backdropProps} />
          ) : null}
          <Animated.View style={[StyleSheet.absoluteFill, { opacity: backdropFade }]}>
            <StoryBackdrop key={backdropState.src || featuredSrc}
              source={backdropState.src || featuredSrc}
              style={StyleSheet.absoluteFill} {...backdropProps} />
          </Animated.View>
        </View>
      ) : null}
      {artworkSpacer ? <View style={{ height: artworkSpacer }} /> : null}
      <Animated.View onLayout={event => setHeadlineHeight(event.nativeEvent.layout.height)}
        style={[styles.headlineBlock, {
          minHeight: wide ? 284 : 184,
          maxWidth: wide ? '58%' : '88%',
          paddingBottom: overlap,
          opacity: textFade,
        }]}>
        {featuredSrc ? (
          <MediaStoryFade direction="left" color={pageBackground} strength={wide ? 0.38 : 0.85}
            style={[styles.textVeil, { right: wide ? -12 : '-45%' }]} />
        ) : null}
        <Text testID="stats-media-story-headline" accessibilityRole="header"
          numberOfLines={1}
          style={[styles.headline, { color: palette.text, fontSize: headlineSize, lineHeight: Math.round(headlineSize * 1.08) }]}>
          {headlineParts(selected.headline).prefix}
          {headlineParts(selected.headline).rest ? (
            <Text style={{ color: palette.link }}>: {headlineParts(selected.headline).rest}</Text>
          ) : null}
        </Text>
        {selected.subtitle ? <Text testID="stats-media-story-subtitle"
          style={[styles.subtitle, { color: palette.textSecondary || palette.textMuted }]}>{selected.subtitle}</Text> : null}
      </Animated.View>
      <View style={{ marginTop: -overlap }}>
        <Rail key={scopeKey} testID="stats-media-story-rail" accessibilityLabel={copy.title}
          items={observations.map(obs => ({ ...obs, id: `${obs.periodId}-${obs.periodIndex}` }))}
          itemWidth={cardWidth} itemGap={CARD_GAP} endPadding={0} contentPadding={4}
          initialScrollIndex={highestScoreIndex(observations)}
          palette={palette} renderItem={renderCard} />
      </View>
    </View>
  </View>;
}

const styles = StyleSheet.create({
  stage: { position: 'relative' },
  // Clipped to the backdrop frame + bleed: the blurred layer is scaled
  // past the frame and would leak a hard edge below it mid-page. The frame
  // starts at the stage top (below the section header) and bleeds past
  // the side gutters only.
  backdropWrap: { position: 'absolute', top: 0, overflow: 'hidden' },
  textVeil: { position: 'absolute', left: -12, top: -12, bottom: 0 },
  headlineBlock: { gap: 8 },
  headline: { fontWeight: '700' },
  subtitle: { fontSize: 15, lineHeight: 22 },
  cardShell: {
    borderRadius: 14,
    borderWidth: 2,
    borderColor: 'transparent',
  },
  emptyCard: {
    borderRadius: 12,
    borderWidth: 2,
    alignItems: 'center',
    justifyContent: 'center',
  },
  emptyCardText: { fontSize: 12, fontWeight: '600' },
  periodLabel: { fontSize: 12, lineHeight: 16, marginTop: 6, fontWeight: '600' },
});
