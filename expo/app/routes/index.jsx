import React, { useEffect, useState } from 'react';
import App from '../../App';
import { subscribeTheme } from '../themeState';
import InteractionPreview from './interaction-preview';
import RailPreview from './rail-preview';
import SearchPreview from './search-preview';
import SheetPreview from './sheet-preview';
import ListPreview from './list-preview';
import LibraryPreview from './library-preview';

export default function Index() {
  // A theme change re-renders the whole app in place (new element, same
  // component instance), so navigation state is kept.
  const [, setVersion] = useState(0);
  useEffect(() => subscribeTheme(() => setVersion(count => count + 1)), []);
  if (__DEV__ && process.env.EXPO_PUBLIC_INTERACTION_PREVIEW) return <InteractionPreview />;
  if (process.env.EXPO_PUBLIC_SEARCH_PREVIEW === '1') return <SearchPreview />;
  if (process.env.EXPO_PUBLIC_SHEET_PREVIEW === '1') return <SheetPreview />;
  if (process.env.EXPO_PUBLIC_LIST_PREVIEW === '1') return <ListPreview />;
  if (process.env.EXPO_PUBLIC_LIBRARY_PREVIEW === '1') return <LibraryPreview />;
  return process.env.EXPO_PUBLIC_RAIL_PREVIEW === '1' ? <RailPreview /> : <App />;
}
