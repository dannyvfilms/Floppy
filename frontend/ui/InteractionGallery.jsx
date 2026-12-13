import React, { useState } from 'react';
import { Text, View } from 'react-native';
import { Button } from './Button';
import { CollectionGroup, CollectionSelectRow, CollectionSwitchRow, CollectionTextRow } from './CollectionCopies';
import { RatingStars } from './RatingStars';
import { FormError, FormStatus } from './MediaCardFormControls';
import { FormSaveBar } from './FormSaveBar';
import { MarkdownNotes } from './MarkdownNotes';
import { SelectField } from './SelectField';

const examples = [
  { label: 'Grouped editor', value: 'group' },
  { label: 'Rating and notes', value: 'rating' },
  { label: 'Save and retry', value: 'feedback' },
];
const states = ['Ready', 'Saving', 'Error', 'Saved'].map(value => ({ value, label: value }));

// Purely local fixtures. Keep a draft while moving between examples.
export function InteractionGallery({ palette, Preview, initial = 'group', variant = 'native', example: controlled, onExample }) {
  const [local, setLocal] = useState(initial);
  const example = controlled ?? local;
  const [title, setTitle] = useState('Weekend watchlist');
  const [visibility, setVisibility] = useState('private');
  const [locked, setLocked] = useState(false);
  const [rating, setRating] = useState(3.5);
  const [notes, setNotes] = useState('**Favorite scene**\n\nThe train arriving at dawn.');
  const [state, setState] = useState('Error');
  const saving = state === 'Saving';
  const failed = state === 'Error';
  return <View style={{ gap: 16 }}>
    <SelectField label="Example" value={example} options={examples} palette={palette}
      onChange={event => { setLocal(event.target.value); onExample?.(event.target.value); }} />
    {example === 'group' ? <>
      <CollectionGroup title="List settings" variant={variant} palette={palette}>
        <CollectionTextRow label="Name" required value={title} editable={!locked} palette={palette}
          onChangeText={setTitle} error={!title.trim() ? 'Enter a list name.' : undefined} />
        <CollectionSelectRow label="Visibility" palette={palette} disabled={locked}
          options={[{ label: 'Private', value: 'private' }, { label: 'Shared', value: 'shared' }]}
          value={visibility} onChange={event => setVisibility(event.target.value)} />
        <CollectionSwitchRow label="Lock editing" value={locked} palette={palette} variant={variant}
          onValueChange={setLocked} />
      </CollectionGroup>
      <FormStatus message={locked ? 'Unlock to edit the list.' : 'Clear the name to see validation, or lock the fields.'} palette={palette} />
    </> : example === 'rating' ? <>
      <Text style={{ color: palette.text }} accessibilityLiveRegion="polite">{rating == null ? 'Unrated' : 'Rating · ' + rating + ' / 5'}</Text>
      <RatingStars value={rating} scaleMax={5} onSelect={setRating} label="Rating"
        palette={{ lit: palette.warning, unlit: palette.textMuted, muted: palette.textSecondary }}
        renderStar={lit => <Text style={{ fontSize: 30, color: lit ? palette.warning : palette.textMuted }}>★</Text>} />
      <MarkdownNotes grouped Preview={Preview} value={notes} onChangeText={setNotes} palette={palette} />
    </> : <>
      <SelectField label="Save state" value={state} options={states} palette={palette}
        onChange={event => setState(event.target.value)} />
      {failed ? <FormError message="Connection lost. Your draft is still here." palette={palette} />
        : <FormStatus tone={saving ? 'loading' : 'muted'} palette={palette}
          message={saving ? 'Waiting for a response…' : 'This demo saves only in memory.'} />}
      <FormSaveBar dirty={state !== 'Saved'} saving={saving} disabled={state === 'Saved'}
        error={failed ? 'Try saving again.' : undefined} saveLabel={failed ? 'Retry' : 'Save changes'}
        onSave={() => setState('Saved')} palette={palette} />
    </>}
  </View>;
}

// Render one source location once, even for shared files with several roots.
export function InteractionInventory({ report, palette, onExample }) {
  const [family, setFamily] = useState('group');
  const [screen, setScreen] = useState('');
  const [mode, setMode] = useState('findings');
  const [limit, setLimit] = useState(4);
  const pattern = report.patterns[family];
  const text = { color: palette.text, fontSize: 14, lineHeight: 20 };
  const muted = { ...text, color: palette.textSecondary, fontSize: 13 };
  const selection = (label, value, options, update) => <SelectField label={label} palette={palette}
    options={options} value={value} onChange={event => { update(event.target.value); setLimit(4); }} />;
  const choices = keys => keys.map(value => ({ value, label: value }));
  const matches = report.rows.filter(row => !screen || (row.screens.length ? row.screens.includes(screen) : screen === 'unplaced'))
    .map(row => ({ ...row, items: row[mode].filter(item => item.id === family) }))
    .filter(row => row.items.length).sort((a, b) => b.items.length - a.items.length);
  const total = matches.reduce((count, row) => count + row.items.length, 0);
  return <View style={{ gap: 12 }}>
    <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 12 }}>
      <View style={{ flexGrow: 1, flexShrink: 1, flexBasis: 140 }}>
        {selection('Family', family, choices(Object.keys(report.patterns).sort()), value => {
          setFamily(value);
          onExample(value);
        })}
      </View>
      <View style={{ flexGrow: 1, flexShrink: 1, flexBasis: 160 }}>
        {selection('Screen', screen, [{ label: 'All screens', value: '' }, ...choices([...report.screens, 'unplaced'])], setScreen)}
      </View>
      <View style={{ flexGrow: 1, flexShrink: 1, flexBasis: 140 }}>
        {selection('Show', mode, [{ label: 'Candidates', value: 'findings' }, { label: 'Canonical uses', value: 'uses' }], setMode)}
      </View>
    </View>
    <Text style={text}>{pattern.use}</Text>
    <Text selectable style={muted}>{Object.entries(pattern.owners).map(([path, names]) => path + ' · ' + names.join(', ')).join('\n')}{'\n'}Example · {pattern.example}</Text>
    <Text style={muted}>Avoid · {pattern.avoid}</Text>
    <Text accessibilityLiveRegion="polite" style={{ ...text, fontWeight: '600' }}>
      {total} {mode === 'uses' ? 'owner and render sites' : 'review candidates'} in {matches.length} files
    </Text>
    {!total ? <FormStatus message="No matching syntax. Check the mounted implementation before concluding parity." palette={palette} /> : null}
    {matches.slice(0, limit).map(row => <View key={row.path} style={{ gap: 3 }}>
      <Text selectable style={text}>{row.path}</Text>
      <Text selectable style={muted}>{row.register || row.layer} · {row.inferred.length ? 'Inferred · ' : ''}
        {row.screens.length ? row.screens.join(', ') : 'Unplaced'} {Object.keys(row.reach).join(' / ')}</Text>
      {[...new Set(row.items.map(item => item.reason || item.name))].map(reason =>
        <Text selectable key={reason} style={{ ...muted, color: palette.link }}>
          {reason} · {row.items.filter(item => (item.reason || item.name) === reason).map(item => item.line).join(', ')}
        </Text>)}
    </View>)}
    {limit < matches.length ? <Button tone="surface" size="base" label="Show more files" onPress={() => setLimit(limit + 8)} /> : null}
  </View>;
}

export function InteractionExplorer({ report, palette, Preview }) {
  const [family, setFamily] = useState('group');
  const [example, setExample] = useState('group');
  const heading = { fontSize: 19, fontWeight: '600', color: palette.text };
  const caption = { fontSize: 13, lineHeight: 19, color: palette.textSecondary, marginBottom: 12 };
  const demo = report.patterns[family].gallery;
  return <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 28, padding: 18 }}>
    <View style={{ flexGrow: 2, flexShrink: 1, flexBasis: 300, minWidth: 0, gap: 6 }}>
      <Text accessibilityRole="header" style={heading}>Component gallery</Text>
      <Text style={caption}>Checkout components · local edits only</Text>
      <InteractionGallery example={example} palette={palette} Preview={Preview} variant="web" onExample={setExample} />
      {!demo ? <Text style={caption}>For {family}, open the registered example. No live demo yet.</Text> : null}
    </View>
    <View style={{ flexGrow: 3, flexShrink: 1, flexBasis: 410, minWidth: 0, gap: 6 }}>
      <Text accessibilityRole="header" style={heading}>Interaction inventory</Text>
      <Text style={caption}>{report.scanned} files · policy {report.policy} · inferred screens share a register or include</Text>
      <InteractionInventory report={report} palette={palette} onExample={id => {
        setFamily(id);
        if (report.patterns[id].gallery) setExample(report.patterns[id].gallery);
      }} />
    </View>
  </View>;
}
