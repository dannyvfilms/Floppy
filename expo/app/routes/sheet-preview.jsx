import { Screen } from '../components/Screen';
import { PreviewFrame } from '../components/PreviewFrame';
import React, { useState } from 'react';
import { Pressable, ScrollView, Text, View } from 'react-native';
import { CalendarLinks } from '../../../frontend/ui/CalendarLinks';
import { RowGroup, ExpandableRow, GroupedTextRow } from '../../../frontend/ui/GroupedRows';
import { DiscoverListPicker } from '../surfaces/DiscoverListPicker';
import { AdaptivePresentationSheet } from '../components/AdaptivePresentationSheet';

const media = [{ value: 'movie', label: 'Movies' }, { value: 'tv', label: 'TV shows' }];
const grouped = process.env.EXPO_PUBLIC_SHEET_PREVIEW === 'grouped';

const destinations = [
  { id: 1, name: 'Weekend picks', itemsCount: 12 },
  { id: 2, name: 'Watch together', itemsCount: 1 },
  { id: 3, name: 'Festival favourites', itemsCount: 8 },
];

export default function SheetPreview() {
  const [open, setOpen] = useState(true);
  const [name, setName] = useState('Weekend picks');
  const [selected, setSelected] = useState('');
  const lists = process.env.EXPO_PUBLIC_SHEET_PREVIEW === 'discover';
  return <PreviewFrame>
    <Screen chrome={false}>
      <Text style={{ color: 'white', fontSize: 26, fontWeight: '600', marginBottom: 20 }}>{selected || 'Sheet preview'}</Text>
      <Pressable accessibilityRole="button" onPress={() => setOpen(true)} style={{ padding: 16, backgroundColor: '#292929', borderRadius: 14 }}>
        <Text style={{ color: 'white', fontSize: 18 }}>Open sheet</Text>
      </Pressable>
      {lists ? <DiscoverListPicker
        picker={open ? { title: 'Midnight Express', lists: destinations, savingId: null } : null}
        onChoose={list => { setSelected(list.name); setOpen(false); }}
        onClose={() => setOpen(false)} /> : <AdaptivePresentationSheet isPresented={open} onDismiss={() => setOpen(false)} onClose={() => setOpen(false)} title={process.env.EXPO_PUBLIC_SHEET_TITLE || (grouped ? 'Grouped controls' : 'Lists')} containerColor="#111111">
        <ScrollView style={{ flex: 1 }} contentContainerStyle={{ paddingHorizontal: 16, paddingTop: 24, paddingBottom: 48 }}>
          {grouped ? <View style={{ gap: 20 }}>
            <RowGroup title="List">
              <GroupedTextRow label="Name" required value={name} onChangeText={setName} error={name.trim() ? undefined : 'Enter a name'} />
              <ExpandableRow label="Genres" summary="3 titles" items={[{ key: 'a', label: 'Drama', count: 2 }, { key: 'b', label: 'Comedy', count: 1 }]} />
            </RowGroup>
            <CalendarLinks releaseMediaTypes={media} historyMediaTypes={media} statuses={[{ value: 'planning', label: 'Planning' }]} />
          </View> : ['Context', 'Plan usage', 'Weekly limits', 'Limit resets'].map((title, index) => <View key={title} style={{ marginBottom: 30 }}>
            <Text style={{ color: '#a4a29c', fontSize: 18, marginBottom: 12 }}>{title}</Text>
            <View style={{ backgroundColor: '#1d1d1d', borderRadius: 24, padding: 24, minHeight: 120 }}>
              <Text style={{ color: 'white', fontSize: 22 }}>{['Context window', 'Current session', 'All models', 'No resets right now'][index]}</Text>
              {index < 3 && <View style={{ height: 8, borderRadius: 4, backgroundColor: '#09284f', marginTop: 16 }}><View style={{ width: '42%', height: 8, backgroundColor: '#3785e6', borderRadius: 4 }} /></View>}
              <Text style={{ color: '#a4a29c', fontSize: 16, marginTop: 12 }}>{index === 0 ? '127.8K of 1M tokens' : 'Preview content'}</Text>
            </View>
          </View>)}
        </ScrollView>
      </AdaptivePresentationSheet>}
    </Screen>
  </PreviewFrame>;
}
