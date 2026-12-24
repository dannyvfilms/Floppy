import React from 'react';
import { Image, ScrollView, Text, View } from 'react-native';
import { StatisticsMediaStory } from '../../../frontend/ui/StatisticsMediaStory';
import { palette, statisticsPalette } from '../theme';
import artworkAsset from '../../assets/floppy-logo.png';

// Review-only route (EXPO_PUBLIC_MEDIA_STORY_PREVIEW=1): renders the real
// shared Your Media Story component with deterministic observation fields,
// including separate cardTitle/cardSubtitle and representative artwork.
// react-native-web has no resolveAssetSource; there Metro already hands over the image address.
const artwork = Image.resolveAssetSource ? Image.resolveAssetSource(artworkAsset).uri : (artworkAsset.uri || artworkAsset);

const observation = (periodId, index, fields) => ({
  periodId,
  periodIndex: index,
  elapsedDays: 30,
  periodLabel: fields.periodLabel,
  empty: false,
  headline: fields.headline,
  subtitle: fields.subtitle,
  cardTitle: fields.cardTitle,
  cardSubtitle: fields.cardSubtitle,
  score: fields.score,
  mediaTypes: ['movie'],
  representative: {
    key: `preview-${index}`,
    kind: 'movie',
    title: fields.representativeTitle,
    image: artwork,
    landscape: artwork,
    href: '',
  },
  contributors: [],
});

const model = {
  highlightCardWidth: 190,
  mediaTypes: { selected: [] },
  mediaStory: {
    granularity: 'month',
    periods: [
      { id: '2026-04', granularity: 'month', label: 'April' },
      { id: '2026-05', granularity: 'month', label: 'May' },
      { id: '2026-06', granularity: 'month', label: 'June' },
    ],
    byScope: {
      all: [
        observation('2026-04', 0, {
          periodLabel: 'April',
          headline: 'April: A New High for Talking Animals in This Range',
          subtitle:
            'You spent 8h 30min watching 5 movies featuring Talking Animals, including Sing, Zootopia 2, and GOAT.',
          cardTitle: 'Talking Animals',
          cardSubtitle: '5 movies · 8h 30min',
          representativeTitle: 'Sing',
          score: 44.2,
        }),
        observation('2026-05', 1, {
          periodLabel: 'May',
          headline: 'May: Stealth games',
          subtitle:
            'Stealth games accounted for 97% of your gaming time, led by 007 First Light and Assassin’s Creed.',
          cardTitle: 'Stealth games',
          cardSubtitle: '97% of gaming time',
          representativeTitle: 'Assassin’s Creed',
          score: 39.1,
        }),
        observation('2026-06', 2, {
          periodLabel: 'June',
          headline: 'June: Grand Theft Auto VI Takes Over',
          subtitle:
            'You spent 31h 38min playing Grand Theft Auto VI across 15 sessions, accounting for 97% of your gaming time.',
          cardTitle: 'Grand Theft Auto VI',
          cardSubtitle: '97% of gaming time',
          representativeTitle: 'Grand Theft Auto VI',
          score: 61.4,
        }),
      ],
    },
  },
};

export default function MediaStoryPreview() {
  return (
    <ScrollView
      style={{ flex: 1, backgroundColor: palette.background }}
      contentContainerStyle={{ padding: 16, paddingTop: 56 }}
    >
      <Text style={{ color: palette.textMuted, marginBottom: 12 }}>
        Your Media Story preview
      </Text>
      <View style={{ width: 380 }}>
        <StatisticsMediaStory
          model={model}
          palette={statisticsPalette}
          labels={{
            title: 'Your Media Story',
            copy: 'Patterns in what held your attention over time.',
          }}
        />
      </View>
    </ScrollView>
  );
}
