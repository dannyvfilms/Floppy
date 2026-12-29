import { uiMessage, uiText } from './uiText';
import React, { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { Badge } from './Badge';
import { Button } from './Button';
import { ConfirmDialog } from '../settings/ConfirmDialog';
import { DropdownItem, DropdownMenu, DropdownSeparator } from './DropdownMenu';
import { FormSaveBar } from './FormSaveBar';
import { GroupedRow, GroupedSelectRow, GroupedSwitchRow, GroupedTextRow, RowGroup } from './GroupedRows';
import { IconButton } from './IconButton';
import { MarkdownNotes } from './MarkdownNotes';
import { FormError, FormStatus } from './MediaCardFormControls';
import { NumberPickerRow } from './NumberPickerRow';
import { RatingStars } from './RatingStars';
import { SelectField } from './SelectField';
import { Spinner } from './Spinner';
import { Title } from './Title';
import { ToggleChip } from './ToggleChip';
import { TrackDateRow } from './TrackDateRow';
import { actionIcons } from './actionIcons';

// Every shared control as its owner draws it. Examples pass values and the
// theme, never a look, so changing a component here is changing it everywhere.
// State is local and nothing is saved.
const tones = ['primary', 'surface', 'ghost', 'text', 'text-quiet', 'ghost-danger', 'danger-solid', 'danger-deep'];
const buttonSizes = [['sm', uiText('Small')], ['md', uiText('Medium')], ['lg', uiText('Large')]];
const buttonStates = [[uiText('Ready'), {}], [uiText('Busy'), { busy: true }], [uiText('Disabled'), { disabled: true }]];
const visibility = [{ label: uiText('Private'), value: 'private' }, { label: uiText('Followers'), value: 'followers' }, { label: uiText('Public'), value: 'public' }];
const nothing = () => {};

function Example({ name, palette, children, wrap = false }) {
  return <View style={styles.example}>
    <Text style={[styles.name, { color: palette.textMuted }]}>{name}</Text>
    <View style={wrap ? styles.wrap : styles.stack}>{children}</View>
  </View>;
}

function Actions({ palette }) {
  const [saved, setSaved] = useState(false);
  return <>
    <Example name={uiText("Tones")} palette={palette} wrap>
      {tones.map(tone => <Button key={tone} tone={tone} label={tone} width="auto" onPress={nothing} />)}
      <Button tone="surface" chip label={uiText("chosen value")} width="auto" onPress={nothing} />
    </Example>
    <Example name={uiText("Sizes")} palette={palette} wrap>
      {buttonSizes.map(([size, label]) => <Button key={size} tone="primary" size={size} label={label} width="auto" onPress={nothing} />)}
    </Example>
    <Example name={uiText("States")} palette={palette} wrap>
      {buttonStates.map(([label, state]) => <Button key={label} tone="primary" label={label} width="auto" onPress={nothing} {...state} />)}
    </Example>
    <Example name={uiText("Settings save bar")} palette={palette}>
      <FormSaveBar dirty={!saved} onSave={() => setSaved(true)} palette={palette} />
    </Example>
  </>;
}

function Confirmation({ palette }) {
  const [open, setOpen] = useState(false);
  const [message, setMessage] = useState(uiText('Nothing is deleted here.'));
  const close = text => { setOpen(false); setMessage(text); };
  return <Example name={uiText("Remove something for good")} palette={palette}>
    <Button tone="ghost-danger" label={uiText("Delete list")} width="auto" onPress={() => setOpen(true)} />
    <FormStatus message={message} palette={palette} />
    <ConfirmDialog visible={open} title={uiText("Delete Weekend watchlist?")} message={uiText("Its 12 items stay in your library.")}
      confirmLabel={uiText("Delete list")} palette={palette} onCancel={() => close(uiText('Kept.'))} onConfirm={() => close(uiText('Confirmed.'))} />
  </Example>;
}

function Groups({ palette }) {
  const [name, setName] = useState(uiText('Weekend watchlist'));
  const [shown, setShown] = useState('private');
  const [locked, setLocked] = useState(false);
  return <>
    <Example name={uiText("Editable group")} palette={palette}>
      <RowGroup title={uiText("List settings")} palette={palette}>
        <GroupedTextRow label={uiText("Name")} required value={name} editable={!locked} palette={palette} onChangeText={setName}
          error={name.trim() ? undefined : uiText('Enter a list name.')} />
        <GroupedSelectRow label={uiText("Visibility")} value={shown} options={visibility} disabled={locked} palette={palette}
          onChange={event => setShown(event.target.value)} />
        <GroupedSwitchRow label={uiText("Lock editing")} value={locked} palette={palette} onValueChange={setLocked} />
      </RowGroup>
    </Example>
    <Example name={uiText("Information group")} palette={palette}>
      <RowGroup title={uiText("About")} note={uiText("A note explains the whole group.")} palette={palette}>
        <GroupedRow label={uiText("Items")} value="12" palette={palette} />
        <GroupedRow label={uiText("Collaborators")} value={uiText("Sam, Alex")} chevron palette={palette} onPress={nothing} />
      </RowGroup>
    </Example>
  </>;
}

function Selection({ palette }) {
  const [value, setValue] = useState('private');
  const [anchor, setAnchor] = useState(null);
  const trigger = React.useRef(null);
  const open = () => trigger.current?.measureInWindow((x, y, width, height) => setAnchor({ x, y, width, height }));
  const close = () => setAnchor(null);
  return <>
    <Example name={uiText("Choose one value")} palette={palette}>
      <SelectField label={uiText("Visibility")} value={value} options={visibility} palette={palette} onChange={event => setValue(event.target.value)} />
      <SelectField label={uiText("Disabled")} value={value} options={visibility} disabled palette={palette} onChange={nothing} />
    </Example>
    <Example name={uiText("Menu of commands")} palette={palette}>
      <View ref={trigger} collapsable={false} style={styles.trigger}>
        <Button tone="surface" label={uiText("List actions")} expanded={Boolean(anchor)} width="auto" onPress={open} />
      </View>
      <DropdownMenu open={Boolean(anchor)} anchor={anchor} align="start" closeLabel={uiText("Close menu")} palette={palette} onClose={close}>
        <DropdownItem label={uiText("Rename")} palette={palette} onPress={close} />
        <DropdownItem label={uiText("Pin to sidebar")} checked palette={palette} onPress={close} />
        <DropdownSeparator palette={palette} />
        <DropdownItem label={uiText("Delete list")} danger palette={palette} onPress={close} />
      </DropdownMenu>
    </Example>
  </>;
}

function Feedback({ palette }) {
  return <>
    <Example name={uiText("Beside the field it is about")} palette={palette}><FormError message={uiText("Connection lost. Your draft is still here.")} palette={palette} /></Example>
    <Example name={uiText("Waiting")} palette={palette}><FormStatus tone="loading" message={uiText("Waiting for a response…")} palette={palette} /></Example>
    <Example name={uiText("Finished")} palette={palette}><FormStatus message={uiText("Saved.")} palette={palette} /></Example>
    <Example name={uiText("Spinner")} palette={palette}><Spinner color={palette.accent} /></Example>
  </>;
}

function Rating({ palette }) {
  const [stars, setStars] = useState(3.5);
  const [score, setScore] = useState('8');
  const [open, setOpen] = useState(false);
  return <>
    <Example name={stars === null ? uiText('Stars · unrated') : uiMessage('Stars · %(value_1)s of 5', stars)} palette={palette}>
      <RatingStars value={stars} scaleMax={5} label={uiText("Rating")} onSelect={setStars}
        palette={{ lit: palette.warning, unlit: palette.textMuted, muted: palette.textSecondary }}
        renderStar={lit => <Text style={[styles.star, { color: lit ? palette.warning : palette.textMuted }]}>★</Text>} />
    </Example>
    <Example name={uiText("Number")} palette={palette}>
      <RowGroup title={uiText("Score")} palette={palette}>
        <NumberPickerRow label={uiText("Score")} value={score} min={0} max={10} step={0.5} open={open} onOpenChange={setOpen}
          palette={palette} onChange={setScore} onClear={() => setScore('')} />
      </RowGroup>
    </Example>
  </>;
}

function Notes({ palette, Preview }) {
  const [value, setValue] = useState(uiText('**Favorite scene**\n\nThe train arriving at dawn.'));
  return <Example name={uiText("Write and preview")} palette={palette}>
    <MarkdownNotes grouped Preview={Preview} value={value} onChangeText={setValue} palette={palette} />
  </Example>;
}

function Dates({ palette }) {
  const [value, setValue] = useState('2026-12-21');
  const [mode, setMode] = useState(null);
  return <Example name={uiText("Date row, one calendar open at a time")} palette={palette}>
    <RowGroup title={uiText("Dates")} palette={palette}>
      <TrackDateRow label={uiText("Finished")} value={value} mode={mode} onModeChange={setMode} onChange={setValue} palette={palette} />
    </RowGroup>
  </Example>;
}

function Badges({ palette }) {
  return <Example name={uiText("Read-only labels")} palette={palette} wrap>
    {[uiText('Science fiction'), '2024', '4K'].map(label => <Badge key={label} label={label}
      palette={{ outline: { color: palette.textSecondary, borderWidth: 1, borderColor: palette.border } }} />)}
  </Example>;
}

function Chips({ palette }) {
  const [on, setOn] = useState(true);
  return <Example name={uiText("Toggle")} palette={palette}>
    <ToggleChip label={uiText("Show finished")} onLabel={uiText("Shown")} offLabel={uiText("Hidden")} value={on} palette={palette} onChange={setOn} />
  </Example>;
}

function Icons({ palette }) {
  return <Example name={uiText("Icon buttons")} palette={palette} wrap>
    {[[uiText('Confirm'), {}], [uiText('Disabled'), { disabled: true, dimmed: true }]].map(([label, state]) =>
      <IconButton key={label} label={label} icon={actionIcons.check} onPress={nothing}
        palette={{ ...palette, surface: palette.surfaceStrong, surfaceHover: palette.surfaceMuted }} {...state} />)}
  </Example>;
}

function Titles({ palette }) {
  return <Example name={uiText("Title sizes")} palette={palette}>
    {['page', 'heading', 'sheet', 'dialog', 'compact'].map(size => <Title key={size} size={size} color={palette.text}>{size}</Title>)}
  </Example>;
}

const galleries = {
  action: [uiText('Buttons and saving'), Actions],
  confirmation: [uiText('Confirmation'), Confirmation],
  group: [uiText('Grouped rows'), Groups],
  selection: [uiText('Selection and menus'), Selection],
  feedback: [uiText('Status and errors'), Feedback],
  rating: [uiText('Rating'), Rating],
  date: [uiText('Dates'), Dates],
  markdown: [uiText('Notes'), Notes],
  badge: [uiText('Badges'), Badges],
  chip: [uiText('Toggles'), Chips],
  icon: [uiText('Icon buttons'), Icons],
  typography: [uiText('Titles'), Titles],
};
export const galleryFamilies = Object.keys(galleries);

/** One family's live examples. Without `onFamily` the host page owns the choice. */
export function InteractionGallery({ family = 'action', onFamily, palette, Preview }) {
  const Examples = galleries[family]?.[1];
  return <View style={styles.gallery}>
    {onFamily ? <SelectField label={uiText("Component")} value={family} palette={palette}
      options={galleryFamilies.map(value => ({ value, label: galleries[value][0] }))}
      onChange={event => onFamily(event.target.value)} /> : null}
    {Examples ? <Examples key={family} palette={palette} Preview={Preview} />
      : <FormStatus message={uiText("No live example yet.")} palette={palette} />}
  </View>;
}

const styles = StyleSheet.create({
  gallery: { gap: 28 },
  example: { gap: 10 },
  name: { fontSize: 12, lineHeight: 16 },
  stack: { gap: 12 },
  wrap: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 12 },
  trigger: { alignSelf: 'flex-start' },
  star: { fontSize: 30 },
});
