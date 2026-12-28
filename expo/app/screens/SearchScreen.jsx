import React, { useEffect, useMemo, useRef } from 'react';
import { Text } from 'react-native';
import { SearchPageView } from '../../../frontend/pages/SearchPageView';
import { ManualEntryView } from '../../../frontend/pages/ManualEntryView';
import { useManualEntryForm } from '../../../frontend/pages/useManualEntryForm';
import { Button } from '../../../frontend/ui/Button';
import { Screen } from '../components/Screen';
import { palette } from '../theme';
import { createSearchTransport } from '../data/searchTransport';
import { renderSelectRowPicker } from '../surfaces/SelectRowPicker';
import SearchResultsSlot from '../surfaces/SearchResultsSlot';

// The web page has no search field of its own: the header search (ShellSlot)
// submits here with `query` and `mediaType`, so the page only renders results.
// It opens empty until a query arrives in the route params.
function CreateEntry() {
  const transport = useMemo(() => createSearchTransport(), []);
  const form = useManualEntryForm(transport);
  if (!form.options) return <>
    <Text style={{ color: palette.textMuted }}>{form.error || 'Loading...'}</Text>
    {form.error ? <Button label="Try again" onPress={form.retry} /> : null}
  </>;
  return <ManualEntryView palette={palette} renderPicker={renderSelectRowPicker} {...form.viewProps} />;
}

export default function SearchScreen({ params, navigate, replaceParams }) {
  const scrollRef = useRef(null);
  const scrollOffset = useRef(params?.scrollOffset || 0);
  const restoreOffset = useRef(params?.scrollOffset || 0);
  const viewportHeight = useRef(0);
  const contentHeight = useRef(0);
  const searchKey = JSON.stringify([params?.query, params?.mediaType, params?.gridRow]);
  const previousSearch = useRef(searchKey);
  const resetScroll = () => {
    restoreOffset.current = 0;
    scrollOffset.current = 0;
    scrollRef.current?.scrollTo({ y: 0, animated: false });
  };
  useEffect(() => {
    if (previousSearch.current !== searchKey) {
      previousSearch.current = searchKey;
      resetScroll();
    }
  }, [searchKey]);
  const openScreen = (screen, nextParams) => {
    // Save the position on the history entry before opening its destination.
    replaceParams?.({ scrollOffset: scrollOffset.current });
    navigate?.(screen, nextParams);
  };
  const restoreScroll = () => {
    if (!restoreOffset.current || !viewportHeight.current || !scrollRef.current) return;
    const available = Math.max(0, contentHeight.current - viewportHeight.current);
    if (!available) return;
    scrollRef.current.scrollTo({ y: Math.min(restoreOffset.current, available), animated: false });
    // Rows may arrive in stages. Keep the requested offset until it fits.
    if (available >= restoreOffset.current) restoreOffset.current = 0;
  };
  return <Screen chrome={false} scrollRef={scrollRef}
    onScroll={event => { if (!restoreOffset.current) scrollOffset.current = event.nativeEvent.contentOffset.y; }}
    onScrollLayout={event => { viewportHeight.current = event.nativeEvent.layout.height; restoreScroll(); }}
    onContentSizeChange={(_width, height) => { contentHeight.current = height; restoreScroll(); }}>
    {params?.createEntry ? <CreateEntry /> : <SearchPageView
      results={<SearchResultsSlot
        query={params?.query || ''}
        mediaType={params?.mediaType || 'all'}
        navigate={openScreen}
        filters={params?.filters}
        onChangeFilters={filters => {
          resetScroll();
          replaceParams?.({ filters, scrollOffset: 0 });
        }}
        focusRowId={params?.gridRow || ''}
        onFocusRow={row => openScreen('Search', {
          query: params?.query || '', mediaType: params?.mediaType || 'all', filters: params?.filters, ...(row ? { gridRow: String(row.rowId) } : {}),
        })}
        onOpenDetail={card => openScreen('Detail', { item: card })}
      />}
    />}
  </Screen>;
}
