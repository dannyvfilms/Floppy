import React, { useMemo } from 'react';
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
  return <Screen chrome={false}>
    {params?.createEntry ? <CreateEntry /> : <SearchPageView
      results={<SearchResultsSlot
        query={params?.query || ''}
        mediaType={params?.mediaType || 'all'}
        navigate={navigate}
        filters={params?.filters}
        onChangeFilters={filters => replaceParams?.({ filters })}
        focusRowId={params?.gridRow || ''}
        onFocusRow={row => navigate('Search', {
          query: params?.query || '', mediaType: params?.mediaType || 'all', filters: params?.filters, ...(row ? { gridRow: String(row.rowId) } : {}),
        })}
        onOpenDetail={card => navigate('Detail', { item: card })}
      />}
    />}
  </Screen>;
}
