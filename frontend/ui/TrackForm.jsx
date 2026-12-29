import { uiLabels, uiMessage, uiText } from './uiText';
import React, { useEffect, useRef, useState } from 'react';
import { ScrollView, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { Button } from './Button';
import { Icon } from './Icon';
import { Title } from './Title';
import { ModalCloseButton } from './Modal';
import { DateTimePicker } from './DateTimePicker';
import {
  FormError,
  FormHeader,
  EditorActions,
  FormStatus,
} from './MediaCardFormControls';
import { MarkdownNotes } from './MarkdownNotes';
import { ReviewShareFields } from './ReviewShareFields';
import { RatingStars } from './RatingStars';
import { NumberStepper } from './NumberPickerRow';
import { TrackTabs, trackTabItems } from './TrackFormTabs';
import { RowGroup, GroupColumns, GroupedRow, GroupedSelectRow, GroupedTextRow } from './GroupedRows';
import { PeopleRow } from './PeopleRow';
import { WHEN_LABELS, whenKind, whenNote, whenOptions } from './trackWhen';
import { sharedNote } from './watchTogetherApi';
import { scoreInputToStored, validateTrackValues } from './mediaCardForms';
import { actionIcons } from './actionIcons';
import { TrackDateRow } from './TrackDateRow';
import { formatTrackDuration, durationToMinutes, parseTrackDurationMinutes } from './trackDuration';
import { RatingCriteriaSheet, RatingScaleButton } from './RatingCriteriaSheet';
import { overallSummary } from './ratingScaleModel';
import { EDITION_REQUIRED_MESSAGE } from './floppyIdentity';
import { themePalette } from './themePalette';

const MOBILE_WEB_MAX_WIDTH = 1024;
// C-ROW.8: the desktop editor's label column.
const LABEL_COLUMN = 104;
// Touch rows need more room for a date and a time beside the label.
const TOUCH_COLUMN = 320;
const CHANGED_MS = 1200;
// The second group is named after what the entry is.
const ABOUT_KINDS = { game: 'session', boardgame: 'play', music: 'listen', podcast: 'listen',
  book: 'read', manga: 'read', comic: 'read', comicissue: 'read' };
const ABOUT_TITLES = uiLabels({ session: 'This session', play: 'This play', listen: 'This listen', read: 'This read', watch: 'This watch' });

const DEFAULT_LABELS = uiLabels({
  title: 'Tracking',
  close: 'Close',
  loading: 'Loading',
  loadFailed: "Couldn't load this form.",
  retry: 'Try again',
  save: 'Save',
  saving: 'Saving',
  delete: 'Delete',
  required: '%s is required.',
  invalidNumber: 'Enter a number.',
  minimum: 'Must be at least %s.',
  maximum: 'Must be at most %s.',
  dateOrder: 'End date must be on or after the start date.',
  dateTime: {},
});

const DEFAULT_PALETTE = themePalette([
  'text', 'textSecondary', 'textMuted', 'surface', 'surfaceDim', 'surfaceStrong', 'border', 'accent',
  'accentContrast:onAccentStrong', 'danger',
], {
  inputBorder: '#4b5563',
  radius: 8,
  focusStyle: {},
  dateTime: {},
  rating: {
    lit: '#f59e0b',
    unlit: '#52525b',
    muted: '#a1a1aa',
    focusStyle: {},
  },
});

// Same two strokes as templates/app/icons/x.svg, so the close button matches the old dialog.
const X_ICON = {
  viewBox: '0 0 24 24',
  root: { fill: 'none', stroke: 'currentColor', 'stroke-width': '2', 'stroke-linecap': 'round', 'stroke-linejoin': 'round' },
  children: [
    { tag: 'path', attrs: { d: 'M18 6 6 18' }, children: [] },
    { tag: 'path', attrs: { d: 'm6 6 12 12' }, children: [] },
  ],
};

function fieldType(field) {
  if (field.options?.length) return 'select';
  if (field.type === 'date' || field.name === 'start_date' || field.name === 'end_date') return 'date';
  if (field.type === 'textarea') return 'textarea';
  if (field.type === 'number') return 'number';
  if (field.type === 'rating') return 'rating';
  return 'text';
}

function HeaderBar({ title, subtitle, closeLabel, onClose, closeRef, palette }) {
  return <View style={[styles.bar, { backgroundColor: palette.surface, borderColor: palette.border }]}>
    <View style={styles.barText}>
      <Title size="bar" numberOfLines={2} color={palette.text}>{title}</Title>
      {subtitle ? <Text style={[styles.barSubtitle, { color: palette.textMuted }]}>{subtitle}</Text> : null}
    </View>
    {onClose ? <ModalCloseButton ref={closeRef} accessibilityRole="button" accessibilityLabel={closeLabel}
      onPress={onClose} style={({ focused }) => [styles.barClose, focused && palette.focusStyle]}>
      <Icon spec={X_ICON} color={palette.textMuted} size={20} />
    </ModalCloseButton> : null}
  </View>;
}

// Stored 0-10 score -> the number a viewer sees on a 5 or 10 scale.
function scoreToScale(stored, scaleMax) {
  if (stored === '' || stored == null || !Number.isFinite(Number(stored))) return '';
  return String(Number((Number(stored) * scaleMax / 10).toFixed(1)));
}

// Score typed on the viewer's scale (5 or 10) in tenths, as the desktop web form allows (step 0.1).
// The text is kept while typing ("7," is not a number yet); the form value stays on the stored 0-10 scale.
function ScoreRow({ field, value, icon, error, placeholder, palette, onChange }) {
  const scaleMax = field.scaleMax || 10;
  const [draft, setDraft] = useState(null);
  const shown = draft ?? scoreToScale(value, scaleMax);
  return <GroupedTextRow icon={icon} label={field.label} value={shown} error={error}
    placeholder={placeholder} palette={palette} keyboardType="decimal-pad"
    onChangeText={next => { setDraft(next); onChange(scoreInputToStored(next, scaleMax)); }} />;
}

// Progress typed as a duration reads as hrs and min ("2h 15min") until it is being edited.
function DurationRow({ field, value, icon, error, minuteCount, palette, onChange }) {
  const [draft, setDraft] = useState(null);
  const minutes = minuteCount ? Math.trunc(Number(value)) || 0 : parseTrackDurationMinutes(value);
  const shown = draft ?? (minutes ? formatTrackDuration(minutes) : String(value));
  return <GroupedTextRow icon={icon} label={field.label} value={shown}
    onChangeText={next => { setDraft(next); onChange(minuteCount ? durationToMinutes(next) : next); }}
    keyboardType={minuteCount ? 'number-pad' : 'default'} error={error} placeholder={field.placeholder}
    onFocus={() => setDraft(String(value))} onBlur={() => setDraft(null)} palette={palette} />;
}

// One array for every render: a new one each time would restart the highlight effect forever.
const NOTHING_CHANGED = [];

// Tints a row the form just changed for the person, then fades. `icon` is read by RowGroup.
function ChangedRow({ active, palette, children }) {
  return <View style={[styles.changedRow, active && { backgroundColor: palette.surfaceStrong }]}>{children}</View>;
}

export function TrackForm({
  model,
  values = {},
  errors = {},
  status = 'ready',
  serverError = '',
  busy = false,
  labels: suppliedLabels,
  palette: suppliedPalette,
  onChange,
  // The When row (trackWhen.js): its state, the choice handler and the values it just changed.
  when,
  onWhen,
  changed = NOTHING_CHANGED,
  onSearchPeople,
  onSubmit,
  onDelete,
  onRetry,
  onClose,
  showHeader = true,
  closeRef,
  nativeID,
  tabs = [],
  generalPrefix,
  activeTab,
  onTabChange,
  railTabs = false,
  onRetryTabs,
  onTagToggle,
  onShareLink,
  onTagCreate,
  onArtworkSave,
  onMetadataSave,
  onDiscoverToggle,
  secondaryActions = [],
  embedded = false,
  grouped = false,
  // Grouped-list contents inside the host's own tab navigation and footer (web).
  groupedContent = false,
  renderSelectPicker,
  renderMonthYearWheels,
  renderTimeWheels,
  renderNumberWheel,
  MarkdownRenderer,
  renderSheet,
}) {
  const labels = { ...DEFAULT_LABELS, ...(suppliedLabels || {}) };
  const palette = { ...DEFAULT_PALETTE, ...(suppliedPalette || {}) };
  const ratingPalette = { ...DEFAULT_PALETTE.rating, ...(palette.rating || {}) };
  const { height, width } = useWindowDimensions();
  const [localErrors, setLocalErrors] = useState({});
  const [localTab, setLocalTab] = useState('general');
  const [since, setSince] = useState('');
  // The one open date picker, { name, mode }; opening another closes it.
  const [ratingOpen, setRatingOpen] = useState(false);
  const ratingSnapshot = useRef(null);
  const [openPicker, setOpenPicker] = useState(null);
  const [highlighted, setHighlighted] = useState([]);
  useEffect(() => {
    setHighlighted(changed);
    if (!changed.length) return undefined;
    const timer = setTimeout(() => setHighlighted([]), CHANGED_MS);
    return () => clearTimeout(timer);
  }, [changed]);
  const fieldErrors = { ...errors, ...localErrors };
  const selectedTab = activeTab === undefined ? localTab : activeTab;

  function selectTab(id) {
    if (activeTab === undefined) setLocalTab(id);
    onTabChange?.(id);
  }

  // The calendar's own Release Date button is the same choice as the When row's.
  function changeDate(field, next, detail) {
    if (detail?.source === 'suggestion' && onWhen && whenKind(model) === 'sitting' && next === field.suggestionDate) onWhen('release');
    else change(field.name, next);
  }

  // Remember the rating values when the sheet opens so Cancel can put them back.
  function openRating() {
    ratingSnapshot.current = Object.fromEntries(Object.keys(values)
      .filter(key => key.startsWith('criterion:') || key === 'score' || key === 'score_is_manual')
      .map(key => [key, values[key]]));
    setRatingOpen(true);
  }
  function cancelRating() {
    Object.entries(ratingSnapshot.current || {}).forEach(([key, value]) => change(key, value));
    setRatingOpen(false);
  }

  function change(name, value) {
    if (localErrors[name]) setLocalErrors(current => ({ ...current, [name]: '' }));
    onChange?.(name, value);
  }

  function validate(addingWatch = false) {
    const next = validateTrackValues(model, values, labels);
    if (addingWatch && !values.floppy_edition && model?.fields?.some(field => field.name === 'floppy_edition')) {
      next.floppy_edition = EDITION_REQUIRED_MESSAGE;
    }
    setLocalErrors(next);
    return Object.keys(next).length === 0;
  }

  const completed = values.status === 'Completed' || (model?.mediaType === 'episode' && !values.status);

  function submit() {
    if (!validate(model?.variant === 'episode' || (model?.isNew && completed))) return;
    onSubmit?.(values);
  }

  function runSecondary(action) {
    if (!validate(action.key === 'save-as-new' && completed)) return;
    action.onPress?.(action.needsSince ? { ...values, rewatch_started_at: since } : values);
  }

  const sidebar = !embedded && tabs.length > 0;
  // `grouped` is the whole native layout; `groupedContent` takes only its rows and tab bodies, and only
  // where the app shell is in its mobile layout (under 1024 px, so phones and an open iPhone Duo; desktop
  // web keeps its two-column form). The tab navigation keeps its own 640 px rule.
  const contentGrouped = groupedContent && width < MOBILE_WEB_MAX_WIDTH;
  const groupedRows = grouped || contentGrouped;
  const inputPalette = { ...palette, border: palette.inputBorder || palette.border };
  // Native iOS layout (grouped = true): grouped lists of 50 pt rows with a leading icon, like the
  // Collection modal. Dates get their own section.
  const rowIcons = { status: actionIcons.circleCheck, score: actionIcons.star, rating: actionIcons.star,
    progress: actionIcons.historyClock, start_date: actionIcons.calendar, end_date: actionIcons.calendar };
  // While a date picker is open the group drops its icons, so the dividers start at the labels.
  const datesOpen = Boolean(openPicker);
  // The grouped rows speak Expo's plain copy: a form that comes from the server carries its own wording
  // ("Progress (Time Played)", "e.g. Plex, Jellyfin...") that the native sheet never shows.
  const plainField = source => ({ ...source, placeholder: labels.dateTime?.notSet || uiText('Not set'),
    label: source.name === 'progress' ? (labels.progress || uiText('Progress')) : source.label });
  const buildRow = source => {
    const field = plainField(source);
    const type = fieldType(field);
    const value = values[field.name] == null ? '' : values[field.name];
    const error = fieldErrors[field.name];
    const icon = groupedRows ? rowIcons[field.name] || (type === 'date' ? actionIcons.calendar : actionIcons.page) : undefined;
    // A custom rating scale replaces the score picker with a button that opens the criteria sheet.
    if (field.name === 'score' && field.ratingScale) {
      const summary = overallSummary(field.ratingScale, values);
      return <RatingScaleButton key={field.name} grouped icon={icon} label={field.label} error={error} palette={palette}
        placeholder={labels.addRating || uiText('Add Rating')} value={summary.shown}
        onPress={openRating} />;
    }
    if (type === 'select') {
      return <GroupedSelectRow key={field.name} icon={icon} label={field.label} error={error}
        palette={palette} filter popover renderPicker={renderSelectPicker} value={value} options={field.options}
        onChange={event => change(field.name, event.target.value)} />;
    }
    if (type === 'date') {
      // Short labels keep the date and time buttons on one line.
      const dateLabel = field.name === 'start_date' ? (labels.start || uiText('Start')) : field.name === 'end_date' ? (labels.end || uiText('End')) : field.label;
      // A desktop calendar opens over the form, so an open picker never makes one column taller than the other.
      if (!groupedRows) return <View key={field.name}>
        <GroupedRow label={dateLabel} palette={palette}>
          <DateTimePicker plain value={value} trackTime={Boolean(model.trackTime)} use12Hour={model.use12Hour}
            labels={{ ...(labels.dateTime || {}), picker: uiMessage('%(value_1)s date', dateLabel) }} palette={palette.dateTime || {}}
            onChange={(next, detail) => changeDate(field, next, detail)}
            suggestionDate={field.suggestionDate || ''} suggestionLabel={field.suggestionLabel || ''}
            suggestionExtras={field.suggestionExtras || []} runtimeMinutes={field.runtimeMinutes || ''}
            copyValue={field.copyFrom ? (values[field.copyFrom] || '') : ''}
            copyLabel={field.copyFromLabel || ''} copyEmptyMessage={field.copyEmptyMessage || ''} />
        </GroupedRow>
        {error ? <Text accessibilityLiveRegion="polite" style={[styles.rowError, { color: palette.danger }]}>{error}</Text> : null}
      </View>;
      return <TrackDateRow key={field.name} label={dateLabel} icon={datesOpen ? undefined : icon}
        mode={openPicker?.name === field.name ? openPicker.mode : null}
        onModeChange={mode => setOpenPicker(mode ? { name: field.name, mode } : null)} value={value} error={error}
        trackTime={Boolean(model.trackTime)} use12Hour={model.use12Hour} palette={palette} labels={labels.dateTime || {}}
        onChange={(next, detail) => changeDate(field, next, detail)}
        renderMonthYear={renderMonthYearWheels} renderTime={renderTimeWheels} />;
    }
    // Durations read as hrs and min: typed ones (game time, reading time) and numeric minutes.
    const minuteCount = type === 'number' && field.name === 'progress' && field.unit === 'minutes';
    if ((type === 'text' && ['progress', 'reading_time'].includes(field.name)) || minuteCount) {
      return <DurationRow key={field.name} field={field} value={value} icon={icon} error={error}
        minuteCount={minuteCount} palette={palette} onChange={next => change(field.name, next)} />;
    }
    // Score: typed on the viewer's scale (5 or 10, else 10) in tenths, like the desktop web form;
    // a decimal comma reads as a point. A whole-number picker could not hold 7.5.
    if (field.name === 'score' && type === 'number') {
      return <ScoreRow key={field.name} field={field} value={value} icon={icon} error={error}
        placeholder={labels.addRating || uiText('Add Rating')} palette={palette}
        onChange={next => change(field.name, next)} />;
    }
    if (type === 'rating') {
      const numeric = value === '' ? null : Number(value);
      return <GroupedRow key={field.name} icon={icon} label={field.label} palette={palette}>
        <RatingStars scaleMax={Math.max(1, Number(field.max) || 10)} value={Number.isFinite(numeric) ? numeric : null}
          label={field.label} palette={ratingPalette} onSelect={next => change(field.name, next == null ? '' : String(next))}
          renderStar={lit => <Text style={[styles.ratingStar, { color: lit ? ratingPalette.lit : ratingPalette.unlit }]}>★</Text>} />
      </GroupedRow>;
    }
    // Counting up by one (chapters, episodes) keeps its stepper buttons on desktop web.
    if (type === 'number' && !groupedRows) {
      return <View key={field.name}>
        <GroupedRow label={field.label} palette={palette}>
          <View style={styles.stepperField}>
            <NumberStepper variant="field" field={field} value={value} onChange={next => change(field.name, next)}
              error={error} palette={palette} labels={labels} inputStyle={styles.stepperInput} />
          </View>
        </GroupedRow>
        {error ? <Text accessibilityLiveRegion="polite" style={[styles.rowError, { color: palette.danger }]}>{error}</Text> : null}
      </View>;
    }
    // Number and text fields are one inline input; the stepper buttons are a web control.
    return <GroupedTextRow key={field.name} icon={icon} label={field.label} value={value}
      error={error} placeholder={field.placeholder} palette={palette}
      keyboardType={type === 'number' ? 'decimal-pad' : 'default'}
      onChangeText={next => change(field.name, next)} />;
  };
  const rowFor = source => {
    const row = buildRow(source);
    return <ChangedRow key={row.key} icon={row.props.icon} active={highlighted.includes(source.name)} palette={palette}>{row}</ChangedRow>;
  };
  // L-COLUMNS: what happened on one side, how it went on the other. With dates the first group is always When,
  // Status, Start and End; without them the rows are dealt evenly so neither side runs long.
  const kind = when && onWhen ? whenKind(model) : null;
  const rowFields = (model?.fields || []).filter(field => field.name !== 'notes');
  const isTracking = field => field.name === 'status' || fieldType(field) === 'date';
  const rank = field => { const at = ['progress', 'progress_volumes', 'reading_time', 'score', 'entry_source'].indexOf(field.name); return at < 0 ? 2.5 : at; };
  const trackingRows = [...rowFields.filter(field => field.name === 'status'), ...rowFields.filter(field => fieldType(field) === 'date')].map(rowFor);
  const aboutRows = rowFields.filter(field => !isTracking(field)).map((field, index) => ({ field, index }))
    .sort((a, b) => rank(a.field) - rank(b.field) || a.index - b.index).map(entry => rowFor(entry.field));
  const people = Array.isArray(values.watched_with) ? values.watched_with : [];
  if (model?.people && onSearchPeople) aboutRows.push(<PeopleRow key="watched_with" icon={groupedRows ? actionIcons.users : undefined}
    label={labels.with || uiText('With')} people={people} labels={labels.people} disabled={busy} palette={palette}
    onSearch={onSearchPeople} onChange={next => change('watched_with', next)} />);
  if (kind) {
    trackingRows.unshift(<GroupedSelectRow key="when" icon={groupedRows && !datesOpen ? actionIcons.alarmClock : undefined}
      label={labels.when?.when || WHEN_LABELS.when} palette={palette} filter popover renderPicker={renderSelectPicker}
      value={when.choice} options={whenOptions(when, model, values, labels.when)}
      onChange={event => { if (event.target.value !== 'dates') { setOpenPicker(null); onWhen(event.target.value); } }} />);
  } else {
    while (trackingRows.length < aboutRows.length - 1) trackingRows.push(aboutRows.shift());
  }
  const peopleNote = sharedNote(people, labels.people);
  const about = ABOUT_KINDS[model?.mediaType] || 'watch';
  const aboutTitle = labels.about?.[about] || ABOUT_TITLES[about];
  const notes = (model?.fields || []).filter(field => field.name === 'notes').map(field => <MarkdownNotes
    key={field.name} label={field.label} value={values[field.name] == null ? '' : values[field.name]}
    onChangeText={next => change(field.name, next)} hint={field.help}
    placeholder={labels.notesPlaceholder || uiText('Add any notes or comments...')}
    grouped={groupedRows} Preview={MarkdownRenderer}
    error={fieldErrors[field.name]} palette={groupedRows ? palette : inputPalette} />);
  const [shareState, setShareState] = useState('');
  // Sharing sits right under the note it publishes. The link exists once saved.
  const sharing = model?.review && notes.length ? <ReviewShareFields key="sharing"
    visibility={values.review_visibility} spoilers={values.review_contains_spoilers}
    hasText={Boolean(String(values.notes || '').trim())}
    onVisibilityChange={next => change('review_visibility', next)}
    onSpoilersChange={next => change('review_contains_spoilers', next)}
    onShare={model.review.url && onShareLink ? () => onShareLink(model.review.url)
      .then(result => setShareState(result === 'copied' ? 'copied' : ''))
      .catch(() => setShareState('failed')) : undefined}
    labels={{ ...labels.review, ...(shareState ? { share: shareState === 'copied'
      ? (labels.review?.copied || uiText('Link copied')) : (labels.review?.shareFailed || uiText("Couldn't share")) } : {}) }}
    disabled={busy} palette={palette} renderPicker={renderSelectPicker} /> : null;
  const deleteButton = model?.deleteAction && onDelete
    ? <Button label={labels.delete} tone="danger-solid" disabled={busy}
      onPress={() => onDelete(values)} /> : null;
  const renderSecondary = action => <View key={action.key} style={styles.secondary}>
    <Button label={action.label} tone={action.tone || 'surface'} disabled={busy || action.disabled} onPress={() => runSecondary(action)} />
    {action.needsSince ? <View style={styles.since}>
      <Text style={[styles.sinceLabel, { color: palette.textSecondary }]}>{labels.since || uiText('Since')}</Text>
      <View style={styles.sinceField}>
        <DateTimePicker value={since} onChange={setSince} trackTime={false}
          labels={{ ...(labels.dateTime || {}), field: labels.since || uiText('Since') }}
          palette={palette.dateTime || {}} />
      </View>
    </View> : null}
  </View>;
  const secondary = secondaryActions.filter(action => action.key !== 'save-as-new').map(renderSecondary);
  const saveAsNew = secondaryActions.filter(action => action.key === 'save-as-new').map(renderSecondary);
  const submitButton = <Button label={busy ? labels.saving : (model?.submitLabel || labels.save)} busy={busy}
    disabled={busy} onPress={submit} />;

  // Entry actions as grouped rows (Expo's pattern, now also the web's grouped contents): save as a new entry,
  // other repeat actions, delete; then the Cancel / primary footer the Collection modal uses.
  const entryRows = groupedRows ? [
    ...secondaryActions.map(action => <GroupedRow key={action.key} label={action.label}
      tone={action.key === 'save-as-new' ? 'accent' : undefined} palette={palette}
      onPress={busy || action.disabled ? undefined : () => runSecondary(action)} />),
    ...(model?.deleteAction && onDelete ? [<GroupedRow key="delete" label={labels.delete} tone="danger" palette={palette}
      onPress={busy ? undefined : () => onDelete(values)} />] : []),
  ] : [];
  const entryActions = entryRows.length ? <RowGroup variant="inset" palette={palette}>{entryRows}</RowGroup> : null;

  const groupedFooter = groupedRows ? <EditorActions
    label={busy ? labels.saving : (model?.submitLabel || labels.save)} busy={busy}
    cancelLabel={labels.cancel || uiText('Cancel')} onCancel={onClose} onSubmit={submit} /> : null;

  // One Save per editor (A-EDITOR): where the Metadata section edits, its own Cancel / Save replaces
  // the entry footer rather than adding a second button above it.
  const metadataSaves = groupedRows && Boolean(onMetadataSave
    && tabs.find(tab => tab.id === selectedTab)?.canEditMetadata);

  // The custom rating scale's criteria sheet; the score row above is only its button.
  const ratingField = (model?.fields || []).find(field => field.name === 'score' && field.ratingScale);
  const ratingSheet = ratingField ? <RatingCriteriaSheet open={ratingOpen} scale={ratingField.ratingScale}
    values={values} onChange={change} onClose={() => setRatingOpen(false)} onCancel={cancelRating} palette={palette}
    renderWheel={renderNumberWheel} renderSheet={renderSheet} labels={labels.rating} subtitle={ratingField.ratingScale.name} /> : null;

  const generalBody = <View style={sidebar ? styles.generalSide : styles.stack}>
    {ratingSheet}
    {generalPrefix}
    <GroupColumns minWidth={groupedRows ? TOUCH_COLUMN : undefined}>
      {trackingRows.length ? <RowGroup key="tracking" variant={groupedRows ? 'inset' : undefined} title={labels.tracking || uiText('Tracking')}
        labelWidth={groupedRows ? 0 : LABEL_COLUMN} palette={palette}
        note={kind ? whenNote(when, model, values, labels.when) : undefined}>{trackingRows}</RowGroup> : null}
      {aboutRows.length ? <RowGroup key="about" variant={groupedRows ? 'inset' : undefined} title={aboutTitle}
        labelWidth={groupedRows ? 0 : LABEL_COLUMN} palette={palette} note={peopleNote || undefined}>{aboutRows}</RowGroup> : null}
    </GroupColumns>
    {notes}
    {sharing}
    {groupedRows ? entryActions : null}
    {groupedRows ? (sidebar ? groupedFooter : null) : sidebar ? <View style={styles.footer}>
      <View style={styles.footerStart}>{deleteButton}{secondary}</View>
      <View style={styles.footerStart}>{saveAsNew}{submitButton}</View>
    </View> : <View style={styles.actions}>
      {submitButton}{deleteButton}{secondary}
    </View>}
  </View>;

  if (sidebar) {
    return <View nativeID={nativeID} style={[styles.shell, {
      backgroundColor: palette.surfaceDim, maxHeight: Math.min(height * 0.92, height - 64) }]}>
      {showHeader ? <HeaderBar title={model?.title || labels.title} subtitle={model?.subtitle}
        closeLabel={labels.close} onClose={onClose} closeRef={closeRef} palette={palette} /> : null}
      {status === 'loading' ? <FormStatus message={labels.loading} tone="loading" palette={palette} /> : null}
      {status === 'error' ? <View style={styles.stack}>
        <FormError message={labels.loadFailed} palette={palette} />
        <Button label={labels.retry} tone="surface" onPress={onRetry} />
      </View> : null}
      {status === 'ready' && model ? <>
        {serverError ? <View style={styles.serverError}><FormError message={serverError} palette={palette} /></View> : null}
        <TrackTabs sidebar grouped={contentGrouped} tabs={tabs} activeId={selectedTab} onChange={selectTab}
          labels={labels} palette={palette} generalContent={generalBody}
          onRetry={onRetryTabs} onTagToggle={onTagToggle} onTagCreate={onTagCreate}
          onArtworkSave={onArtworkSave} onMetadataSave={onMetadataSave} onDiscoverToggle={onDiscoverToggle} />
      </> : null}
    </View>;
  }

  return <View nativeID={nativeID} style={[styles.card,
    embedded && styles.embedded, grouped && styles.groupedCard,
    { backgroundColor: embedded ? 'transparent' : palette.surface, maxHeight: embedded ? undefined : height * 0.88 }]}>
    {showHeader ? <FormHeader title={model?.title || labels.title} closeLabel={labels.close}
      onClose={onClose} closeRef={closeRef} palette={palette} /> : null}
    {status === 'loading' ? <FormStatus message={labels.loading} tone="loading" palette={palette} /> : null}
    {status === 'error' ? <View style={styles.stack}>
      <FormError message={labels.loadFailed} palette={palette} />
      <Button label={labels.retry} tone="surface" onPress={onRetry} />
    </View> : null}
    {status === 'ready' && model ? <ScrollView keyboardShouldPersistTaps="handled" style={grouped ? styles.scrollFill : styles.scroll}
      contentContainerStyle={styles.stack}>
      {model.subtitle ? <View style={styles.subtitleWrap}>
        <FormStatus message={model.subtitle} palette={palette} />
      </View> : null}
      {serverError && (!groupedFooter || metadataSaves) ? <FormError message={serverError} palette={palette} /> : null}
      {grouped && tabs.length && !railTabs ? <View style={styles.sectionPicker}>
        <RowGroup variant="inset" palette={palette}>
          <GroupedSelectRow label={labels.section || 'Section'} icon={actionIcons.list} palette={palette}
            filter popover renderPicker={renderSelectPicker} value={selectedTab}
            options={trackTabItems(tabs, labels)} onChange={event => selectTab(event.target.value)} />
        </RowGroup>
      </View> : null}
      {tabs.length ? <TrackTabs tabs={tabs} activeId={selectedTab} onChange={selectTab}
        grouped={groupedRows} hideNav={grouped} renderSelectPicker={renderSelectPicker}
        labels={labels} palette={palette} generalContent={generalBody}
        onRetry={onRetryTabs} onTagToggle={onTagToggle} onTagCreate={onTagCreate}
        onArtworkSave={onArtworkSave} onMetadataSave={onMetadataSave} onCancel={groupedRows ? onClose : undefined}
        onDiscoverToggle={onDiscoverToggle} /> : generalBody}
      {/* Beside the button that was pressed: the top of a long sheet is out of sight. */}
      {serverError && groupedFooter && !metadataSaves ? <FormError message={serverError} palette={palette} /> : null}
      {metadataSaves ? null : groupedFooter}
    </ScrollView> : null}
  </View>;
}

const styles = StyleSheet.create({
  shell: { width: '100%', borderRadius: 12, overflow: 'hidden', flexShrink: 1 },
  bar: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12,
    paddingHorizontal: 28, paddingVertical: 16, borderBottomWidth: 1 },
  barText: { flexShrink: 1, minWidth: 0 },
    barSubtitle: { fontSize: 14, marginTop: 2 },
  barClose: { padding: 4, borderRadius: 6 },
  serverError: { paddingHorizontal: 24, paddingTop: 12 },
  generalSide: { gap: 20 },
  footer: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 16, marginTop: 4 },
  secondary: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  since: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  sinceLabel: { fontSize: 12 },
  sinceField: { width: 150 },
  footerStart: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: 8 },
  card: {
    width: '100%', borderRadius: 8, padding: 24, gap: 16,
    shadowColor: '#000000', shadowOpacity: 0.35, shadowRadius: 24, shadowOffset: { width: 0, height: 12 }, elevation: 16,
  },
  embedded: {
    borderRadius: 0, padding: 0, shadowOpacity: 0, shadowRadius: 0, shadowOffset: { width: 0, height: 0 }, elevation: 0,
  },
  scroll: { flexGrow: 0 },
  scrollFill: { flex: 1 },
  groupedCard: { flex: 1 },
  stack: { gap: 14 },
  subtitleWrap: { marginTop: -4 },
  // Runs to the group's edges, past its 16 pt row inset.
  changedRow: { marginHorizontal: -16, paddingHorizontal: 16, transitionProperty: 'background-color', transitionDuration: '300ms' },
  stepperField: { flex: 1, minWidth: 0 },
  stepperInput: { borderColor: 'transparent', backgroundColor: 'transparent', paddingLeft: 0 },
  ratingStar: { fontSize: 18 },
  sectionPicker: { marginBottom: 4 },
  rowError: { fontSize: 13, lineHeight: 18, paddingHorizontal: 16, paddingBottom: 10 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 10, marginTop: 4 },
});
