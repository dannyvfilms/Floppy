import React, { useState } from 'react';
import { ScrollView, Text } from 'react-native';
import { HistoryFeed, HistoryDeleteDialog } from '../../../frontend/ui/HistoryFeed.native';
import { PreviewFrame } from '../components/PreviewFrame';
import { palette } from '../theme';

// Review the real History row in Expo Go without an account or a server.
const rows = [
  { title: 'A video with measured playback', channel: 'Example channel', runtime: 480, watch: 520, measured: true, image: 'M7lc1UVf-VE' },
  { title: 'A video with an estimated watch time', channel: 'Example channel', runtime: 300, watch: 82, image: 'aqz-KE-bpKQ' },
  { title: 'A live broadcast', channel: 'Live channel', runtime: null, watch: null, image: 'bKLK_cpRXA0' },
];

export default function HistoryPreview() {
  const [deleting, setDeleting] = useState(null);
  const [entries, setEntries] = useState(() => rows.map(row => ({
    key: row.image, mediaType: 'video', title: row.title, subtitle: row.channel, dateLine: 'Dec 19, 2026',
    canDelete: true, playDeleteUrl: 'preview', canViewActivity: false,
    image: { src: `https://i.ytimg.com/vi/${row.image}/hqdefault.jpg` },
    videoHistory: { channel: row.channel, published_runtime_seconds: row.runtime,
      watch_seconds: row.watch, is_estimate: !row.measured },
  })));
  return <PreviewFrame active="history">
    <ScrollView style={{ flex: 1, backgroundColor: palette.background }} contentContainerStyle={{ padding: 16 }}>
      <Text style={{ color: palette.text, fontSize: 24, fontWeight: '600', marginBottom: 12 }}>History</Text>
      <HistoryFeed chrome={false} display="list" palette={palette} model={{ days: [{ key: 'preview', entries }] }}
        onDeleteEntry={setDeleting} />
      <HistoryDeleteDialog entry={deleting} palette={palette} onClose={() => setDeleting(null)}
        onConfirm={entry => {
          setEntries(current => current.filter(row => row.key !== entry.key));
          setDeleting(null);
        }} />
    </ScrollView>
  </PreviewFrame>;
}
