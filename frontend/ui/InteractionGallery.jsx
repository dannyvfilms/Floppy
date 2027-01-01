import React, { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { AlphabetBar, AlphabetEmpty } from './AlphabetBar';
import { FloatingActionButton } from './FloatingActionButton';
import { ProgressDialog } from './ProgressDialog';
import { ReorderList } from './ReorderList';
import { BulkOptionRow, BulkJobMessage, BulkJobProgress, BulkNote } from './BulkActions';
import { CopyBlock } from './CopyBlock';
import { DetailActivitySubtitle } from './DetailActivitySubtitle';
import { DetailHeader, DetailSynopsis } from './DetailComposition';
import { DetailMetadata } from './DetailSecondary';
import { DetailRelated } from './DetailRelated';
import { ShelfSkeleton } from './HomeShelves';
import { ParentPicker } from './ParentPicker.jsx';
import { ListForm } from './ListFormView';
import { ListsForm } from './ListsFormView';
import { TagAssignmentDialog } from './TagManagement';
import { Insight, TrendBars } from './StatisticsActivity';
import { RankedRows } from './StatisticsRankings';
import { ProviderLogo } from './ProviderLogo';
import { RefreshNotice } from './RefreshNotice';
import { ViewToggle } from './ViewToggle';
import { ListPeople } from './ListPeople';
import { Rail } from './Rail';
import { RailTitle } from './RailTitle';
import { SettingsCard } from '../settings/SettingsCard';
import { CopyField } from './CopyField';
import { ProgressBar } from './ProgressBar';
import { TextField } from './TextField';
import { Tooltip } from './controls/Tooltip';
import { ArtworkImage } from './ArtworkImage';
import { Tabs } from './controls/Navigation';
import { HistoryRow } from './HistoryRow';
import { MediaCard } from './MediaCard';
import { PageBack } from './PageBack';
import { RatingSheet } from './RatingSheet';
import { StatisticsState, StatisticsSummaryCards } from './StatisticsSummary';
import { ToolbarMenu } from './StatisticsToolbar';
import { TrackForm } from './TrackForm';
import { Badge } from './Badge';
import { Button } from './Button';
import { ConfirmDialog } from '../settings/ConfirmDialog';
import { DropdownBackItem, DropdownField, DropdownHeading, DropdownItem, DropdownMenu, DropdownSeparator } from './DropdownMenu';
import { FormSaveBar } from './FormSaveBar';
import { BreakdownCard, BreakdownRow, DisclosureRow, ExpandableRow, GroupBody, GroupColumns, GroupedRow, GroupedSelectRow, GroupedSwitchRow, GroupedTextRow, GroupSurface, ManagementRow, RowGroup } from './GroupedRows';
import { IconButton } from './IconButton';
import { MarkdownNotes } from './MarkdownNotes';
import { EditorActions, FormError, FormSelect, FormStatus } from './MediaCardFormControls';
import { NumberPickerRow, NumberStepper } from './NumberPickerRow';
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
const buttonSizes = [['sm', 'Small'], ['md', 'Medium'], ['lg', 'Large']];
const buttonStates = [['Ready', {}], ['Busy', { busy: true }], ['Disabled', { disabled: true }]];
const visibility = [{ label: 'Private', value: 'private' }, { label: 'Followers', value: 'followers' }, { label: 'Public', value: 'public' }];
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
    <Example name="Settings save bar" palette={palette}>
      <FormSaveBar dirty={!saved} onSave={() => setSaved(true)} palette={palette} />
    </Example>
    <Example name="Tones" palette={palette} wrap>
      {tones.map(tone => <Button key={tone} tone={tone} label={tone} width="auto" onPress={nothing} />)}
      <Button tone="surface" chip label="chosen value" width="auto" onPress={nothing} />
    </Example>
    <Example name="Sizes" palette={palette} wrap>
      {buttonSizes.map(([size, label]) => <Button key={size} tone="primary" size={size} label={label} width="auto" onPress={nothing} />)}
    </Example>
    <Example name="States" palette={palette} wrap>
      {buttonStates.map(([label, state]) => <Button key={label} tone="primary" label={label} width="auto" onPress={nothing} {...state} />)}
    </Example>

  </>;
}

function Confirmation({ palette, initialOpen }) {
  const [open, setOpen] = useState(Boolean(initialOpen));
  const [message, setMessage] = useState('Nothing is deleted here.');
  const close = text => { setOpen(false); setMessage(text); };
  return <Example name="Remove something for good" palette={palette}>
    <Button tone="ghost-danger" label="Delete list" width="auto" onPress={() => setOpen(true)} />
    <FormStatus message={message} palette={palette} />
    <ConfirmDialog visible={open} title="Delete Weekend watchlist?" message="Its 12 items stay in your library."
      confirmLabel="Delete list" palette={palette} onCancel={() => close('Kept.')} onConfirm={() => close('Confirmed.')} />
  </Example>;
}

function Groups({ palette }) {
  const [name, setName] = useState('Weekend watchlist');
  const [shown, setShown] = useState('private');
  const [locked, setLocked] = useState(false);
  return <>
    <Example name="Editable group" palette={palette}>
      <RowGroup title="List settings" palette={palette}>
        <GroupedTextRow label="Name" required value={name} editable={!locked} palette={palette} onChangeText={setName}
          error={name.trim() ? undefined : 'Enter a list name.'} />
        <GroupedSelectRow label="Visibility" value={shown} options={visibility} disabled={locked} palette={palette}
          onChange={event => setShown(event.target.value)} />
        <GroupedSwitchRow label="Lock editing" value={locked} palette={palette} onValueChange={setLocked} />
      </RowGroup>
    </Example>
    <Example name="Information group" palette={palette}>
      <RowGroup title="About" note="A note explains the whole group." palette={palette}>
        <GroupedRow label="Items" value="12" palette={palette} />
        <GroupedRow label="Collaborators" value="Sam, Alex" chevron palette={palette} onPress={nothing} />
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
    <Example name="Choose one value" palette={palette}>
      <SelectField label="Visibility" value={value} options={visibility} palette={palette} onChange={event => setValue(event.target.value)} />
      <SelectField label="Disabled" value={value} options={visibility} disabled palette={palette} onChange={nothing} />
    </Example>
    <Example name="Menu of commands" palette={palette}>
      <View ref={trigger} collapsable={false} style={styles.trigger}>
        <Button tone="surface" label="List actions" expanded={Boolean(anchor)} width="auto" onPress={open} />
      </View>
      <DropdownMenu open={Boolean(anchor)} anchor={anchor} align="start" closeLabel="Close menu" palette={palette} onClose={close}>
        <DropdownItem label="Rename" palette={palette} onPress={close} />
        <DropdownItem label="Pin to sidebar" checked palette={palette} onPress={close} />
        <DropdownSeparator palette={palette} />
        <DropdownItem label="Delete list" danger palette={palette} onPress={close} />
      </DropdownMenu>
    </Example>
  </>;
}

function Feedback({ palette }) {
  return <>
    <Example name="Beside the field it is about" palette={palette}><FormError message="Connection lost. Your draft is still here." palette={palette} /></Example>
    <Example name="Waiting" palette={palette}><FormStatus tone="loading" message="Waiting for a response…" palette={palette} /></Example>
    <Example name="Finished" palette={palette}><FormStatus message="Saved." palette={palette} /></Example>
    <Example name="Spinner" palette={palette}><Spinner color={palette.accent} /></Example>
  </>;
}

function Rating({ palette }) {
  const [stars, setStars] = useState(3.5);
  const [score, setScore] = useState('8');
  const [open, setOpen] = useState(false);
  return <>
    <Example name={stars === null ? 'Stars · unrated' : `Stars · ${stars} of 5`} palette={palette}>
      <RatingStars value={stars} scaleMax={5} label="Rating" onSelect={setStars}
        palette={{ lit: palette.warning, unlit: palette.textMuted, muted: palette.textSecondary }}
        renderStar={lit => <Text style={[styles.star, { color: lit ? palette.warning : palette.textMuted }]}>★</Text>} />
    </Example>
    <Example name="Number" palette={palette}>
      <RowGroup title="Score" palette={palette}>
        <NumberPickerRow label="Score" value={score} min={0} max={10} step={0.5} open={open} onOpenChange={setOpen}
          palette={palette} onChange={setScore} onClear={() => setScore('')} />
      </RowGroup>
    </Example>
  </>;
}

function Notes({ palette, Preview }) {
  const [value, setValue] = useState('**Favorite scene**\n\nThe train arriving at dawn.');
  return <Example name="Write and preview" palette={palette}>
    <MarkdownNotes grouped Preview={Preview} value={value} onChangeText={setValue} palette={palette} />
  </Example>;
}

function Dates({ palette }) {
  const [value, setValue] = useState('2026-12-21');
  const [mode, setMode] = useState(null);
  return <Example name="Date row, one calendar open at a time" palette={palette}>
    <RowGroup title="Dates" palette={palette}>
      <TrackDateRow label="Finished" value={value} mode={mode} onModeChange={setMode} onChange={setValue} palette={palette} />
    </RowGroup>
  </Example>;
}

function Badges({ palette }) {
  return <Example name="Read-only labels" palette={palette} wrap>
    {['Science fiction', '2024', '4K'].map(label => <Badge key={label} label={label}
      palette={{ outline: { color: palette.textSecondary, borderWidth: 1, borderColor: palette.border } }} />)}
  </Example>;
}

function Chips({ palette }) {
  const [on, setOn] = useState(true);
  return <Example name="Toggle" palette={palette}>
    <ToggleChip label="Show finished" onLabel="Shown" offLabel="Hidden" value={on} palette={palette} onChange={setOn} />
  </Example>;
}

function Icons({ palette }) {
  return <Example name="Icon buttons" palette={palette} wrap>
    {[['Confirm', {}], ['Disabled', { disabled: true, dimmed: true }]].map(([label, state]) =>
      <IconButton key={label} label={label} icon={actionIcons.check} onPress={nothing}
        palette={{ ...palette, surface: palette.surfaceStrong, surfaceHover: palette.surfaceMuted }} {...state} />)}
  </Example>;
}

function Titles({ palette }) {
  return <Example name="Title sizes" palette={palette}>
    {['page', 'heading', 'sheet', 'dialog', 'compact'].map(size => <Title key={size} size={size} color={palette.text}>{size}</Title>)}
  </Example>;
}

function Navigation({ palette }) {
  const [tab, setTab] = useState('overview');
  return <Example name="Switch between two views of one provider" palette={palette}>
    <Title size="page" color={palette.text}>Provider details</Title>
    <Tabs label="Provider views" selected={tab} onSelect={setTab} palette={palette}
      items={[{ key: 'overview', label: 'Overview' }, { key: 'activity', label: 'Activity' }]} />
    <FormStatus message={tab === 'overview' ? 'Provider connected' : 'No recent activity'} palette={palette} />
  </Example>;
}

function Back({ palette }) {
  const [detail, setDetail] = useState(true);
  return <Example name="Return from a detail to its parent" palette={palette}>
    {detail ? <><PageBack label="Back to results" onPress={() => setDetail(false)} palette={palette} />
      <Title size="heading" color={palette.text}>Title details</Title></>
      : <Button label="Open title details" onPress={() => setDetail(true)} />}
  </Example>;
}

function Sheet({ palette, renderSheet, initialOpen }) {
  const [open, setOpen] = useState(Boolean(initialOpen));
  return <Example name="Open and dismiss a read-only panel" palette={palette}>
    <Button label="Open activity details" onPress={() => setOpen(true)} />
    <RatingSheet open={open} title="Activity details" subtitle="Last 30 days" onClose={() => setOpen(false)}
      renderSheet={renderSheet} palette={palette} fitContent>
      <FormStatus message="Three sessions this month" palette={palette} />
    </RatingSheet>
  </Example>;
}

function Tracking({ palette, initialOpen }) {
  const [open, setOpen] = useState(Boolean(initialOpen));
  const [values, setValues] = useState({ status: 'In progress' });
  const [saved, setSaved] = useState('');
  const close = () => setOpen(false);
  return <Example name="Edit tracking status and save the preview" palette={palette}>
    <Button label="Edit tracking" onPress={() => setOpen(true)} />
    {saved ? <FormStatus message={saved} palette={palette} /> : null}
    {open ? <TrackForm onClose={close} palette={palette} values={values}
      onSubmit={next => { setSaved('Saved: ' + next.status); close(); }}
      onChange={(name, value) => setValues(current => ({ ...current, [name]: value }))}
      model={{ title: 'Track Census Show', mediaType: 'tv', fields: [{ name: 'status', label: 'Status', type: 'select',
        options: [{ value: 'In progress', label: 'In progress' }, { value: 'Completed', label: 'Completed' }] }] }} /> : null}
  </Example>;
}

const exampleMedia = { title: 'Census Show', href: '#gallery', image: { title: 'Census Show' }, aspectRatio: 2 / 3 };

function Media({ palette }) {
  const [opened, setOpened] = useState(false);
  return <Example name="Open a card from a shelf" palette={palette}>
    <View style={styles.card}><MediaCard model={exampleMedia} palette={palette}
      readOnly onOpen={() => setOpened(true)} /></View>
    {opened ? <FormStatus message="Opened Census Show" palette={palette} /> : null}
  </Example>;
}

function History({ palette }) {
  const [opened, setOpened] = useState(false);
  return <Example name="Open a media item from activity" palette={palette}>
    <HistoryRow entry={{ title: 'Census Show', subtitle: 'Episode 2', mediaType: 'tv' }}
      dateLabel="Today" palette={palette} ranking={{ narrow: true }} onOpen={() => setOpened(true)} />
    {opened ? <FormStatus message="Opened Census Show" palette={palette} /> : null}
  </Example>;
}

function Artwork({ palette }) {
  return <Example name="Reserved poster slot when artwork is missing" palette={palette}>
    <View style={styles.poster}><ArtworkImage title="Census Show" palette={palette}
      style={StyleSheet.absoluteFill} /></View>
  </Example>;
}

function Toolbar({ palette }) {
  const [range, setRange] = useState('Last 30 days');
  return <Example name="Change the period for one section" palette={palette}>
    <ToolbarMenu id="component-preview-period" label={range} palette={palette}
      items={['Last 30 days', 'Last year'].map(label => ({ label, value: label, checked: range === label, onPress: () => setRange(label) }))} />
    <FormStatus message={'Showing ' + range.toLowerCase()} palette={palette} />
  </Example>;
}

function Statistics({ palette }) {
  return <Example name="Read summary metrics before the breakdown" palette={palette}>
    <StatisticsSummaryCards model={{ summary: { totalHours: 14, totalPlays: 3 } }} palette={palette} />
  </Example>;
}

function Surface({ palette }) {
  return <Example name="One surface contains one settings group" palette={palette}>
    <GroupSurface palette={palette}><GroupedRow label="Connection" value="Active" palette={palette} /></GroupSurface>
  </Example>;
}

function CandidateTextField({ palette }) {
  const [name, setName] = useState('Census list');
  return <Example name="Enter a list name" palette={palette}>
    <TextField id="preview-list-name" label="List name" value={name} onChangeText={setName} palette={palette} />
  </Example>;
}

function CandidateSettingsCard({ palette }) {
  return <Example name="Provider connection status" palette={palette}>
    <SettingsCard title="Media server" palette={palette}>
      <FormStatus message="Connected" palette={palette} />
    </SettingsCard>
  </Example>;
}

function CandidateExpandableRow({ palette }) {
  return <Example name="Expand a media breakdown" palette={palette}>
    <RowGroup title="Activity" palette={palette}>
      <ExpandableRow label="TV shows" summary="3 plays" items={[{ key: 'drama', label: 'Drama', count: 3 }]} palette={palette} />
    </RowGroup>
  </Example>;
}

function CandidateProgress({ palette }) {
  const [progress, setProgress] = useState(50);
  return <Example name="Update watch progress" palette={palette}>
    <ProgressBar percent={progress} label={progress + '% watched'} palette={palette} />
    <Button label="Mark another episode watched" onPress={() => setProgress(value => Math.min(100, value + 25))} />
  </Example>;
}

function CandidateTooltip({ palette }) {
  return <Example name="Explain a measurement" palette={palette} wrap>
    <Text style={{ color: palette.text }}>Watch time</Text>
    <Tooltip label="About watch time" text="Time spent watching episodes." palette={palette} />
  </Example>;
}

function CandidateCopyField({ palette }) {
  return <Example name="Copy a sample reference" palette={palette}>
    <CopyField label="Reference" value="FLOPPY-EXAMPLE" onCopy={async () => true} palette={palette} />
  </Example>;
}

function CandidateFields({ palette }) {
  const [shown, setShown] = useState('private');
  const [score, setScore] = useState('8');
  const [message, setMessage] = useState('');
  return <Example name="Form fields in an edit task" palette={palette}>
    <FormSelect label="Visibility" value={shown} options={visibility} onChange={setShown} palette={palette} />
    <NumberStepper label="Score" value={score} min={0} max={10} step={0.5} onChange={setScore} palette={palette} />
    <EditorActions label="Save" cancelLabel="Cancel" onCancel={() => setMessage('Canceled')}
      onSubmit={() => setMessage('Saved ' + shown)} />
    {message ? <FormStatus message={message} palette={palette} /> : null}
  </Example>;
}

function CandidateMenuDetails({ palette, initialOpen }) {
  const trigger = React.useRef(null);
  const [anchor, setAnchor] = useState(null);
  const [query, setQuery] = useState('Drama');
  const close = () => setAnchor(null);
  const open = React.useCallback(() => trigger.current?.measureInWindow(
    (x, y, width, height) => setAnchor({ x, y, width, height }),
  ), []);
  return <Example name="Search within a filter menu level" palette={palette}>
    <View ref={trigger} collapsable={false} style={styles.trigger} onLayout={initialOpen ? open : undefined}>
      <Button tone="surface" label="Open genre filters" onPress={open} />
    </View>
    <DropdownMenu open={Boolean(anchor)} anchor={anchor} align="start" closeLabel="Close filters" palette={palette} onClose={close}>
      <DropdownBackItem label="Filters" onPress={close} palette={palette} />
      <DropdownHeading palette={palette}>Genre</DropdownHeading>
      <DropdownField label="Search genres" value={query} onChangeText={setQuery} palette={palette} />
      <DropdownItem label="Drama" checked palette={palette} onPress={close} />
    </DropdownMenu>
  </Example>;
}

function CandidateBreakdown({ palette }) {
  const [open, setOpen] = useState(true);
  return <Example name="Group and disclose a small breakdown" palette={palette}>
    <GroupColumns>
      <GroupBody>
        <BreakdownCard title="Viewing by type" label="media types" meta="12 plays" defaultExpanded
          segments={[{ key: 'tv', value: 9, color: palette.accent }, { key: 'movie', value: 3, color: palette.surfaceStrong }]} palette={palette}>
          <BreakdownRow label="TV" count={9} palette={palette} />
          <BreakdownRow label="Movies" count={3} palette={palette} />
        </BreakdownCard>
        <DisclosureRow label="About these totals" open={open} onPress={() => setOpen(value => !value)} palette={palette}>
          <FormStatus message="Includes the last 30 days." palette={palette} />
        </DisclosureRow>
      </GroupBody>
    </GroupColumns>
  </Example>;
}

function CandidateRail({ palette }) {
  const [opened, setOpened] = useState('');
  const items = [{ ...exampleMedia }, { ...exampleMedia, title: 'Weekend Special' }];
  return <Example name="Open a title from a horizontal rail" palette={palette}>
    <RailTitle color={palette.text}>Recent titles</RailTitle>
    <Rail items={items} renderItem={item => <MediaCard model={item} palette={palette} readOnly
      onOpen={() => setOpened(item.title)} />} showArrows={false} itemWidth={144} palette={palette} />
    {opened ? <FormStatus message={'Opened ' + opened} palette={palette} /> : null}
  </Example>;
}

function CandidateBulk({ palette }) {
  const [done, setDone] = useState(6);
  return <Example name="Check progress of a batch action" palette={palette}>
    <BulkJobMessage palette={palette}>Updating the selected titles</BulkJobMessage>
    <BulkJobProgress label="Updated" total={12} done={done} palette={palette} />
    <BulkNote palette={palette}>Unchanged titles stay in the library.</BulkNote>
    <Button label="Simulate another completed item" onPress={() => setDone(value => Math.min(12, value + 1))} />
  </Example>;
}

function CandidatePeople({ palette }) {
  const [person, setPerson] = useState('');
  return <Example name="Open a person from the credits" palette={palette}>
    <ListPeople title="Cast" people={[{ id: 1, name: 'Sam Rivera', department: 'Acting' }]}
      palette={palette} onOpen={item => setPerson(item.name)} />
    {person ? <FormStatus message={'Opened ' + person} palette={palette} /> : null}
  </Example>;
}

function CandidateReading({ palette, Preview }) {
  return <Example name="Read exported notes" palette={palette}>
    <DetailActivitySubtitle text="3 episodes • 2 hours" color={palette.textSecondary} />
    <Preview markdown={'**My notes**\n\nWatched on a rainy evening.'} palette={palette} />
    <CopyBlock label="Export sample" text="Census Show, Episode 2" onCopy={async () => true} palette={palette} />
  </Example>;
}

function CandidateOrder({ palette }) {
  const [items, setItems] = useState(['Census Show', 'Weekend Special']);
  const move = (from, to) => setItems(current => {
    const next = [...current];
    const [item] = next.splice(from, 1);
    next.splice(to, 0, item);
    return next;
  });
  return <Example name="Reorder titles in a list" palette={palette}>
    <ReorderList items={items} keyForItem={item => item} labelForItem={item => item} onMove={move}
      icon={actionIcons.grip || actionIcons.menu} palette={palette}
      renderItem={(item, index, handle) => <GroupedRow label={item} value={String(index + 1)} accessory={handle} palette={palette} />} />
  </Example>;
}

function CandidateAlphabet({ palette }) {
  const [initial, setInitial] = useState('A');
  const options = ['A', 'B', 'C'].map(value => ({ value, label: value, selected: value === initial, href: '#gallery' }));
  const select = (event, option) => { event?.preventDefault?.(); setInitial(option.value); };
  return <Example name="Jump to a letter in the catalog" palette={palette}>
    <View style={styles.alphabet}>
      <AlphabetBar options={options} label="Jump to a letter" onNavigate={select}
        palette={{ ...palette, selectedText: palette.accent, mutedText: palette.textSecondary,
          letterSize: 16, captionSize: 13, badgeText: palette.text }} />
    </View>
    <AlphabetEmpty title={'No titles beginning with ' + initial} clearLabel="Clear letter"
      option={options[0]} onNavigate={select} palette={{ ...palette, badgeText: palette.text }} />
  </Example>;
}

function CandidateBulkOption({ palette }) {
  const [current, setCurrent] = useState('keep');
  return <Example name="Choose how a batch handles existing entries" palette={palette}>
    <BulkOptionRow label="Keep saved values" detail="Leave entries you already tracked alone"
      selected={current === 'keep'} onPress={() => setCurrent('keep')} palette={palette} />
    <BulkOptionRow label="Replace saved values" detail="Apply the new value to each selected item"
      selected={current === 'replace'} onPress={() => setCurrent('replace')} palette={palette} />
  </Example>;
}

function CandidateProgressDialog({ palette, renderSheet, initialOpen }) {
  const [open, setOpen] = useState(Boolean(initialOpen));
  return <Example name="Inspect progress details" palette={palette}>
    <FloatingActionButton label="Open progress" icon={actionIcons.info} palette={palette} onPress={() => setOpen(true)} />
    {open ? <ProgressDialog visible renderSheet={renderSheet} title="Watching progress" palette={palette}
      model={{ summary: { watched: 3, total: 9 }, seasons: [] }} onClose={() => setOpen(false)} /> : null}
  </Example>;
}

function CandidateTitleDetails({ palette }) {
  const model = { title: 'Census Show', subtitle: 'Series · 2026', synopsis: {
    text: 'A records clerk discovers an unlisted street on a map of her hometown. She starts knocking on doors and finds that each neighbour remembers a different version of the same summer. Keeping the town records straight becomes a mystery of its own.',
  } };
  return <Example name="Read a synopsis and title facts" palette={palette}>
    <DetailHeader model={model} compact palette={palette} />
    <DetailSynopsis model={model} palette={palette} />
    <DetailMetadata palette={palette} facts={[
      { key: 'status', label: 'Status', values: [{ text: 'Returning series' }] },
      { key: 'runtime', label: 'Runtime', values: [{ text: '48 min' }] },
    ]} />
  </Example>;
}

function CandidateRelated({ palette }) {
  const [opened, setOpened] = useState('');
  return <Example name="Browse related titles" palette={palette}>
    <DetailRelated palette={palette} onOpen={item => setOpened(item.title)} model={{ mediaType: 'tv',
      sections: [{ id: 'similar', label: 'Similar series', items: [
        { id: 'census', title: 'Census Show', mediaType: 'tv' },
        { id: 'weekend', title: 'Weekend Special', mediaType: 'tv' },
        { id: 'harbor', title: 'Harbor Lights', mediaType: 'tv' },
      ] }],
    }} />
    {opened ? <FormStatus message={'Opened ' + opened} palette={palette} /> : null}
  </Example>;
}

function CandidateShelfLoading({ palette }) {
  const [ready, setReady] = useState(false);
  return <Example name="Reserve space while a shelf is loading" palette={palette}>
    {ready ? <CandidateRelated palette={palette} /> : <ShelfSkeleton palette={palette} itemWidth={144} />}
    <Button label={ready ? 'Show loading shelf' : 'Show loaded shelf'} onPress={() => setReady(value => !value)} />
  </Example>;
}

const activityBars = [
  { name: 'Monday', short: 'Mon', value: 3, lines: ['3 h'] },
  { name: 'Tuesday', short: 'Tue', value: 1, lines: ['1 h'] },
  { name: 'Wednesday', short: 'Wed', value: 2, lines: ['2 h'] },
];
function CandidateActivityChart({ palette }) {
  const [active, setActive] = useState(null);
  const bar = activityBars[active ?? 0];
  const color = palette.link || palette.accent;
  return <Example name="Inspect a day of viewing activity" palette={palette}>
    <Insight headline={bar.value + ' hours'} sentence={'Viewing on ' + bar.name} color={color} palette={palette} />
    <TrendBars bars={activityBars} color={color} palette={palette} active={active} leader={0} onPick={setActive} />
  </Example>;
}

const rankingRows = [
  { key: 'census', title: 'Census Show', kind: 'tv', minutes: 180, subtitle: '3 hours' },
  { key: 'weekend', title: 'Weekend Special', kind: 'tv', minutes: 60, subtitle: '1 hour' },
];
function CandidateRanking({ palette }) {
  const [selected, setSelected] = useState('');
  return <Example name="Inspect ranked titles by time watched" palette={palette}>
    <RankedRows rows={rankingRows} denominator={240} testID="gallery-ranks" palette={palette}
      narrow onSelect={row => setSelected(row.title)} />
    {selected ? <FormStatus message={'Opened ' + selected} palette={palette} /> : null}
  </Example>;
}

function CandidateParentSearch({ palette }) {
  const [query, setQuery] = useState('Census');
  const [selection, setSelection] = useState(null);
  const results = [{ id: 'census', title: 'Census Show', subtitle: 'Series · 2026' }];
  return <Example name="Find the parent series for an entry" palette={palette}>
    <View style={styles.parentSearch}>
      <ParentPicker plain title="Parent series" query={query}
        results={results.filter(item => item.title.toLowerCase().includes(query.trim().toLowerCase()))}
        selectedId={selection} onQueryChange={setQuery} onSelect={item => setSelection(item.id)} palette={palette} />
    </View>
  </Example>;
}

function CandidateProviderLogo({ palette, providerLogoSource }) {
  return <Example name="Identify a streaming provider" palette={palette}>
    <GroupedRow label="Netflix" palette={palette}>
      <ProviderLogo source={providerLogoSource} style={styles.providerLogo} />
    </GroupedRow>
  </Example>;
}

const reviewLists = { lists: [{ id: 'weekend', name: 'Weekend watchlist' }, { id: 'later', name: 'Watch later' }] };
function CandidateListMembership({ palette, renderSheet, initialOpen }) {
  const [open, setOpen] = useState(initialOpen);
  const [membership, setMembership] = useState({ weekend: true });
  return <Example name="Change which lists contain this title" palette={palette}>
    <Button label="Choose lists" onPress={() => setOpen(true)} />
    <RatingSheet renderSheet={renderSheet} open={open} title="Census Show lists"
      palette={palette} onClose={() => setOpen(false)}>
      <ListsForm model={reviewLists} membership={membership} palette={palette} showHeader={false}
        onToggle={item => setMembership(current => ({ ...current, [item.id]: !current[item.id] }))} />
    </RatingSheet>
  </Example>;
}

function CandidateListEditor({ palette, renderSheet, initialOpen }) {
  const [open, setOpen] = useState(initialOpen);
  const [list, setList] = useState({ name: 'Weekend watchlist', visibility: 'private' });
  return <Example name="Edit a list's name and visibility" palette={palette}>
    <Button label="Edit list" onPress={() => setOpen(true)} />
    {open ? <ListForm mode="edit" list={list} palette={palette} renderSheet={renderSheet}
      onClose={() => setOpen(false)} onSubmit={updated => { setList({ ...list, ...updated }); setOpen(false); }} /> : null}
    <FormStatus message={list.name} palette={palette} />
  </Example>;
}

function CandidateTagAssignment({ palette, initialOpen }) {
  const [open, setOpen] = useState(initialOpen);
  const [tags, setTags] = useState([
    { id: 1, name: 'Weekend', hasTag: true },
    { id: 2, name: 'Rewatch', hasTag: false },
  ]);
  return <Example name="Apply tags to a series" palette={palette}>
    <Button label="Choose tags" onPress={() => setOpen(true)} />
    <TagAssignmentDialog open={open} item={{ title: 'Census Show', mediaType: 'tv' }}
      tags={tags} palette={palette} onClose={() => setOpen(false)}
      onToggle={tag => setTags(current => current.map(item => item.id === tag.id
        ? { ...item, hasTag: !item.hasTag } : item))} />
  </Example>;
}

function CandidateFeedback({ palette }) {
  const [refreshing, setRefreshing] = useState(false);
  const [retrying, setRetrying] = useState(false);
  return <>
    <Example name="Show saved data when refresh fails" palette={palette}>
      <RefreshNotice state={refreshing ? 'loading' : 'error'} palette={palette}
        onRetry={refreshing ? undefined : () => setRefreshing(true)} />
      <GroupedRow label="Census Show" value="3 hours" palette={palette} />
    </Example>
    <Example name="Recover when statistics could not load at all" palette={palette}>
      <StatisticsState kind={retrying ? 'loading' : 'error'} palette={palette} onRetry={() => setRetrying(true)} />
    </Example>
  </>;
}

function CandidateManagementRow({ palette }) {
  const [message, setMessage] = useState('');
  return <Example name="Manage a saved collection" palette={palette}>
    <RowGroup title="Collections" palette={palette}>
      <ManagementRow title="Weekend watchlist" detail="12 titles" primary={{
        label: 'Edit Weekend watchlist', onPress: () => setMessage('Opened list settings.'),
      }} actions={[{
        key: 'share', label: 'Share', onPress: () => setMessage('Opened sharing options.'),
      }]} menuLabel="More actions for Weekend watchlist" palette={palette} />
    </RowGroup>
    {message ? <FormStatus message={message} palette={palette} /> : null}
  </Example>;
}

const views = [
  { value: 'grid', label: 'Grid', icon: 'grid' },
  { value: 'list', label: 'List', icon: 'list' },
];
function CandidateViewToggle({ palette }) {
  const [view, setView] = useState('grid');
  return <Example name="Choose how library titles are laid out" palette={palette}>
    <ViewToggle options={views} value={view} label="Library view" onChange={setView} palette={palette} />
    <FormStatus message={view === 'grid' ? 'Grid view selected' : 'List view selected'} palette={palette} />
  </Example>;
}

const galleries = {
  action: ['Buttons and saving', Actions],
  confirmation: ['Confirmation', Confirmation],
  group: ['Grouped rows', Groups],
  selection: ['Selection and menus', Selection],
  feedback: ['Status and errors', Feedback],
  rating: ['Rating', Rating],
  date: ['Dates', Dates],
  markdown: ['Notes', Notes],
  badge: ['Badges', Badges],
  chip: ['Toggles', Chips],
  icon: ['Icon buttons', Icons],
  typography: ['Titles', Titles],
  heading: ['Headings', Titles],
  navigation: ['Navigation', Navigation],
  back: ['Back', Back],
  sheet: ['Read-only sheet', Sheet],
  tracking: ['Tracking editor', Tracking],
  media: ['Media card', Media],
  artwork: ['Artwork', Artwork],
  history: ['History row', History],
  'content-row': ['Content row', History],
  toolbar: ['Section toolbar', Toolbar],
  statistics: ['Statistics', Statistics],
  surface: ['Surface', Surface],
  'grouped-form': ['Grouped form', Groups],
  'gap-text-field': ['Text field', CandidateTextField],
  'gap-settings-card': ['Settings card', CandidateSettingsCard],
  'gap-expandable-row': ['Expandable row', CandidateExpandableRow],
  'gap-progress-bar': ['Progress bar', CandidateProgress],
  'gap-tooltip': ['Tooltip', CandidateTooltip],
  'gap-copy-field': ['Copy field', CandidateCopyField],
  'gap-editor-fields': ['Editor fields', CandidateFields],
  'gap-menu-details': ['Menu details', CandidateMenuDetails],
  'gap-breakdown': ['Breakdown', CandidateBreakdown],
  'gap-rail': ['Media rail', CandidateRail],
  'gap-bulk-feedback': ['Bulk feedback', CandidateBulk],
  'gap-people': ['Credits', CandidatePeople],
  'gap-reading': ['Reading and export', CandidateReading],
  'gap-order': ['Reorder list', CandidateOrder],
  'gap-alphabet': ['Alphabet navigation', CandidateAlphabet],
  'gap-bulk-option': ['Bulk option', CandidateBulkOption],
  'gap-progress-dialog': ['Progress dialog', CandidateProgressDialog],
  'gap-title-details': ['Title details', CandidateTitleDetails],
  'gap-related-titles': ['Related titles', CandidateRelated],
  'gap-shelf-loading': ['Loading shelf', CandidateShelfLoading],
  'gap-activity-chart': ['Activity chart', CandidateActivityChart],
  'gap-ranked-rows': ['Ranked rows', CandidateRanking],
  'gap-parent-search': ['Parent search', CandidateParentSearch],
  'gap-provider-logo': ['Provider logo', CandidateProviderLogo],
  'gap-native-section-headings': ['Native section headings', null],
  'gap-list-membership': ['List membership', CandidateListMembership],
  'gap-list-editor': ['List editor', CandidateListEditor],
  'gap-tag-assignment': ['Tag assignment', CandidateTagAssignment],
  'gap-refresh-feedback': ['Refresh feedback', CandidateFeedback],
  'gap-management-row': ['Management row', CandidateManagementRow],
  'gap-view-toggle': ['View toggle', CandidateViewToggle],
};
export const galleryFamilies = Object.keys(galleries);

/** One family's live examples. Without `onFamily` the host page owns the choice. */
export function InteractionGallery({ family = 'action', onFamily, palette, Preview, renderSheet, initialOpen = false, NativeSectionExamples, providerLogoSource }) {
  const Examples = family === 'gap-native-section-headings' ? NativeSectionExamples : galleries[family]?.[1];
  return <View style={styles.gallery}>
    {onFamily ? <SelectField label="Component" value={family} palette={palette}
      options={galleryFamilies.map(value => ({ value, label: galleries[value][0] }))}
      onChange={event => onFamily(event.target.value)} /> : null}
    {Examples ? <Examples key={family} palette={palette} Preview={Preview} renderSheet={renderSheet}
      initialOpen={initialOpen} providerLogoSource={providerLogoSource} />
      : <FormStatus message="No live example yet." palette={palette} />}
  </View>;
}

const styles = StyleSheet.create({
  gallery: { gap: 28 },
  alphabet: { height: 96 },
  card: { width: 180 },
  poster: { width: 112, aspectRatio: 2 / 3 },
  parentSearch: { minHeight: 122 },
  providerLogo: { width: 64, height: 24 },
  example: { gap: 10 },
  name: { fontSize: 12, lineHeight: 16 },
  stack: { gap: 12 },
  wrap: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 12 },
  trigger: { alignSelf: 'flex-start' },
  star: { fontSize: 30 },
});
