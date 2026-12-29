import React, { useEffect, useState } from 'react';
import { useLocalSearchParams } from 'expo-router';
import App from '../../App';
import { subscribeTheme } from '../themeState';
import InteractionPreview from './interaction-preview';
import RailPreview from './rail-preview';
import SearchPreview from './search-preview';
import SheetPreview from './sheet-preview';
import ListPreview from './list-preview';
import MusicPreview from './music-preview';
import RatingPreview from './rating-preview';
import BrowsePreview from './browse-preview';
import LibraryPreview from './library-preview';
import StatisticsPreview from './statistics-preview';
import MediaStoryPreview from './media-story-preview';
import GameGroupPreview from './game-group-preview';
import HistoryPreview from './history-preview';

export default function Index() {
  const { playbackSession } = useLocalSearchParams();
  // A theme change re-renders the whole app in place (new element, same
  // component instance), so navigation state is kept.
  const [, setVersion] = useState(0);
  useEffect(() => subscribeTheme(() => setVersion(count => count + 1)), []);
  if (__DEV__ && process.env.EXPO_PUBLIC_INTERACTION_PREVIEW) return <InteractionPreview />;
  if (process.env.EXPO_PUBLIC_MUSIC_PREVIEW) return <MusicPreview scene={process.env.EXPO_PUBLIC_MUSIC_PREVIEW} />;
  if (process.env.EXPO_PUBLIC_RATING_PREVIEW) return <RatingPreview scene={process.env.EXPO_PUBLIC_RATING_PREVIEW} />;
  if (process.env.EXPO_PUBLIC_BROWSE_PREVIEW) return <BrowsePreview scene={process.env.EXPO_PUBLIC_BROWSE_PREVIEW} />;
  if (process.env.EXPO_PUBLIC_SEARCH_PREVIEW === '1') return <SearchPreview />;
  if (['1', 'grouped', 'discover'].includes(process.env.EXPO_PUBLIC_SHEET_PREVIEW)) return <SheetPreview />;
  if (process.env.EXPO_PUBLIC_LIST_PREVIEW === '1') return <ListPreview />;
  if (process.env.EXPO_PUBLIC_LIBRARY_PREVIEW === '1') return <LibraryPreview />;
  if (process.env.EXPO_PUBLIC_STATISTICS_PREVIEW === '1') return <StatisticsPreview />;
  if (process.env.EXPO_PUBLIC_MEDIA_STORY_PREVIEW === '1') return <MediaStoryPreview />;
  if (process.env.EXPO_PUBLIC_GAME_GROUP_PREVIEW) return <GameGroupPreview scene={process.env.EXPO_PUBLIC_GAME_GROUP_PREVIEW} />;
  if (process.env.EXPO_PUBLIC_HISTORY_PREVIEW === '1') return <HistoryPreview />;
  return process.env.EXPO_PUBLIC_RAIL_PREVIEW === '1' ? <RailPreview /> : <App playbackSession={playbackSession} />;
}
