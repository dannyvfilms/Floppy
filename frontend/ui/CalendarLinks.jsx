import { uiLabels, uiMessage, uiText } from './uiText';
import React, { useEffect, useMemo, useState } from 'react';
import {
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  useWindowDimensions,
  View,
} from 'react-native';
import { Badge } from './Badge';
import { Button } from './Button.jsx';
import { RowGroup, GroupedRow, GroupedSwitchRow } from './GroupedRows';
import { SelectField } from './SelectField';
import { actionIcons } from './actionIcons';

const FALLBACK_PALETTE = {
  surface: '#27272a',
  surfaceStrong: '#3f3f46',
  surfaceDim: '#1f1f23',
  border: '#3f3f46',
  text: '#fafafa',
  textSecondary: '#d4d4d8',
  textMuted: '#a1a1aa',
  accent: '#6366f1',
  accentStrong: '#4f46e5',
  accentText: '#ffffff',
  link: '#818cf8',
};

const DEFAULT_LABELS = uiLabels({
  title: 'Calendar links',
  releasesHelp: 'Add this link to any calendar app to see upcoming releases there.',
  historyHelp: 'Add this link to any calendar app to see what you watched, read and played, on the day you logged it.',
  releasesTab: 'Upcoming releases',
  historyTab: 'Watch history',
  mediaTypes: 'Media Types',
  status: 'Status',
  releaseDates: 'Movie Release Dates',
  releaseMediaHelp: 'Choose which media types to include in this calendar URL.',
  historyMediaHelp: 'Music, podcasts and videos start off because they add many entries.',
  statusHelp: 'Choose which statuses to include in this calendar URL.',
  releaseDatesHelp: 'Choose which digital and physical release dates to include in this calendar URL.',
  subscription: 'Subscription link',
  ics: 'ICS',
  copy: 'Copy link',
  copied: 'Copied',
  download: 'Download calendar',
  unavailable: 'No calendar link is available.',
});

function mergePalette(palette) {
  return { ...FALLBACK_PALETTE, ...(palette || {}) };
}

function mergeLabels(labels) {
  return { ...DEFAULT_LABELS, ...(labels || {}) };
}

function valuesFor(items) {
  return (items || []).map((item) => item.value);
}

function selectedValues(value, available) {
  if (!Array.isArray(value)) {
    return [...available];
  }
  return value.filter((item) => available.includes(item));
}

function toggle(values, value) {
  return values.includes(value)
    ? values.filter((item) => item !== value)
    : [...values, value];
}

function encode(value) {
  return encodeURIComponent(String(value));
}

function withQuery(baseUrl, pairs) {
  if (!baseUrl) {
    return '';
  }
  const query = pairs
    .map(([key, value]) => `${encode(key)}=${encode(value)}`)
    .join('&');
  return query ? `${baseUrl}?${query}` : baseUrl;
}

export function releaseCalendarLinkUrl(baseUrl, {
  mediaTypes = [],
  statuses = [],
  releaseTypes = [],
  allReleaseTypes = [],
}) {
  const pairs = [];
  mediaTypes.forEach((value) => pairs.push(['media_types', value]));
  statuses.forEach((value) => pairs.push(['status', value]));
  if (releaseTypes.length < allReleaseTypes.length) {
    releaseTypes.forEach((value) => pairs.push(['release_types', value]));
    if (!releaseTypes.length) {
      pairs.push(['release_types', 'none']);
    }
  }
  return withQuery(baseUrl, pairs);
}

export function historyCalendarLinkUrl(baseUrl, { mediaTypes = [] }) {
  return withQuery(
    baseUrl,
    mediaTypes.length
      ? mediaTypes.map((value) => ['media_types', value])
      : [['media_types', 'none']],
  );
}

export function CalendarLinks({
  sessionRequired = false,
  initialFeed = 'releases',
  releaseMediaTypes = [],
  historyMediaTypes = [],
  statuses = [],
  releaseTypes = [],
  initialReleaseMediaTypes,
  initialHistoryMediaTypes,
  initialStatuses,
  initialReleaseTypes,
  releaseBaseUrl = '',
  historyBaseUrl = '',
  labels,
  palette,
  embedded = false,
  renderFeedPicker,
  onFeedChange,
  onSelectionChange,
  onCopyLink,
  onDownload,
}) {
  const { width } = useWindowDimensions();
  const colors = mergePalette(palette);
  const copy = mergeLabels(labels);
  const wide = width >= 768;
  const grouped = !embedded || !wide;
  const styles = useMemo(() => createStyles(colors, wide, embedded), [colors, width, embedded]);
  const allReleaseTypeValues = useMemo(() => valuesFor(releaseTypes), [releaseTypes]);
  const [feed, setFeed] = useState(initialFeed === 'history' ? 'history' : 'releases');
  const [selections, setSelections] = useState(() => ({
    releaseMediaTypes: selectedValues(initialReleaseMediaTypes, valuesFor(releaseMediaTypes)),
    historyMediaTypes: selectedValues(initialHistoryMediaTypes, valuesFor(historyMediaTypes)),
    statuses: selectedValues(initialStatuses, valuesFor(statuses)),
    releaseTypes: selectedValues(initialReleaseTypes, allReleaseTypeValues),
  }));
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!copied) {
      return undefined;
    }
    const timer = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(timer);
  }, [copied]);

  const exportUrl = feed === 'history'
    ? historyCalendarLinkUrl(historyBaseUrl, { mediaTypes: selections.historyMediaTypes })
    : releaseCalendarLinkUrl(releaseBaseUrl, {
      mediaTypes: selections.releaseMediaTypes,
      statuses: selections.statuses,
      releaseTypes: selections.releaseTypes,
      allReleaseTypes: allReleaseTypeValues,
    });

  function changeFeed(value) {
    if (value === feed) {
      return;
    }
    setFeed(value);
    setCopied(false);
    onFeedChange?.({ feed: value, ...selections });
  }

  async function copyLink() {
    if (!exportUrl || !onCopyLink) {
      return;
    }
    try {
      await onCopyLink(exportUrl);
      setCopied(true);
    } catch (error) {
      setCopied(false);
    }
  }

  const feedOptions = [
    { value: 'releases', label: copy.releasesTab },
    { value: 'history', label: copy.historyTab },
  ];
  const pickerOptions = [
    { value: 'releases', label: uiText('Upcoming Releases'), displayLabel: 'Upcoming' },
    { value: 'history', label: uiText('Watch History'), displayLabel: 'History' },
  ];
  const selectedPicker = pickerOptions.find(option => option.value === feed);
  const mediaOptions = feed === 'history' ? historyMediaTypes : releaseMediaTypes;

  const badgePalette = {
    outline: {
      color: colors.textSecondary,
      borderColor: colors.border,
      borderWidth: 1,
    },
  };

  if (sessionRequired) return <View style={styles.card}>
    <Text style={styles.title}>{copy.title}</Text>
    <Text style={styles.help}>{uiText("Sign in with your username and password to manage this.")}</Text>
  </View>;

  // Expo and mobile web share the grouped-card layout (Collection sheet pattern);
  // desktop web keeps its original single card with tabs.
  const variant = embedded ? 'web' : 'inset';
  const shared = { ...colors, surfaceMuted: colors.surfaceDim, accentContrast: colors.accentText };
  const mediaKey = feed === 'history' ? 'historyMediaTypes' : 'releaseMediaTypes';
  function switchRows(items, key) {
    const selection = selections[key];
    return items.map(item => {
      const checked = selection.includes(item.value);
      function change() {
        const next = { ...selections, [key]: toggle(selection, item.value) };
        setSelections(next);
        setCopied(false);
        onSelectionChange?.({ feed, ...next });
      }
      return grouped
        ? <GroupedSwitchRow key={item.value} icon={item.icon} label={item.label} value={checked}
            palette={shared} variant={variant} onValueChange={change} />
        : <OptionSwitch key={item.value} label={item.label} checked={checked} styles={styles} onPress={change} />;
    });
  }

  if (grouped) {
    const actions = [
      onCopyLink && exportUrl ? <GroupedRow key="copy" label={uiText("Copy Calendar")} value={copied ? 'Copied' : 'Copy'}
        icon={actionIcons.link} palette={shared} onPress={copyLink} /> : null,
      onDownload && exportUrl ? <GroupedRow key="download" label={uiText("Download Calendar")} value="Download"
        icon={actionIcons.download} palette={shared} onPress={() => onDownload(exportUrl)} /> : null,
    ];
    return <View style={styles.linksStack}>
      <RowGroup title={uiText("Calendar Links")} palette={shared} variant={variant}>
        <GroupedRow label={uiText("Calendar Type")} icon={actionIcons.calendar} palette={shared}>
          {renderFeedPicker ? renderFeedPicker({ value: feed, options: pickerOptions, onChange: changeFeed, palette: colors }) : <SelectField label={uiText("Calendar Type")} labelHidden value={feed} options={pickerOptions} displayValue={selectedPicker.displayLabel} palette={shared}
            accessibilityLabel={uiMessage("Calendar Type: %(value_1)s", selectedPicker.label)}
            onChange={event => changeFeed(event.target.value)} popover
            triggerStyle={styles.pickerTrigger} triggerTextStyle={styles.pickerValue}
            indicator={<Text style={styles.pickerIndicator}>⌃{'\n'}⌄</Text>} />}
        </GroupedRow>
      </RowGroup>
      <RowGroup title={uiText("Media Types")} palette={shared} variant={variant}>{switchRows(mediaOptions, mediaKey)}</RowGroup>
      {feed === 'releases' && statuses.length ? <RowGroup title={uiText("Status")} palette={shared} variant={variant}>{switchRows(statuses, 'statuses')}</RowGroup> : null}
      {feed === 'releases' && releaseTypes.length ? <RowGroup title={uiText("Release Dates")} palette={shared} variant={variant}>{switchRows(releaseTypes, 'releaseTypes')}</RowGroup> : null}
      {actions.some(Boolean) ? <RowGroup title={copy.ics} palette={shared} variant={variant}>{actions}</RowGroup> : null}
    </View>;
  }

  return <View style={styles.card}>
    <Text style={styles.title}>{copy.title}</Text>
    <Text style={styles.help}>{feed === 'history' ? copy.historyHelp : copy.releasesHelp}</Text>

    <View style={styles.tabs} accessibilityRole="tablist">
      {feedOptions.map((option) => <Pressable
        key={option.value}
        accessibilityRole="tab"
        accessibilityLabel={option.label}
        accessibilityState={{ selected: feed === option.value }}
        onPress={() => changeFeed(option.value)}
        style={({ pressed }) => [
          styles.tab,
          feed === option.value && styles.tabSelected,
          pressed && styles.pressed,
        ]}>
        <Text style={[styles.tabText, feed === option.value && styles.tabTextSelected]}>
          {option.label}
        </Text>
      </Pressable>)}
    </View>

    {feed === 'history' ? <View style={styles.section}>
      <Text style={styles.sectionTitle}>{copy.mediaTypes}</Text>
      <Text style={styles.sectionHelp}>{copy.historyMediaHelp}</Text>
      <View style={styles.options}>
        {switchRows(historyMediaTypes, 'historyMediaTypes')}
      </View>
    </View> : <View style={styles.releaseSections}>
      <View style={styles.section}>
        <Text style={styles.sectionTitle}>{copy.mediaTypes}</Text>
        <Text style={styles.sectionHelp}>{copy.releaseMediaHelp}</Text>
        <View style={styles.options}>
          {switchRows(releaseMediaTypes, 'releaseMediaTypes')}
        </View>
      </View>

      <View style={styles.section}>
        <Text style={styles.sectionTitle}>{copy.status}</Text>
        <Text style={styles.sectionHelp}>{copy.statusHelp}</Text>
        <View style={styles.options}>
          {switchRows(statuses, 'statuses')}
        </View>
      </View>

      {releaseTypes.length ? <View style={styles.section}>
        <Text style={styles.sectionTitle}>{copy.releaseDates}</Text>
        <Text style={styles.sectionHelp}>{copy.releaseDatesHelp}</Text>
        <View style={styles.options}>
          {switchRows(releaseTypes, 'releaseTypes')}
        </View>
      </View> : null}
    </View>}

    <View style={styles.urlBlock}>
      {!embedded ? <View style={styles.urlHeader}>
        <Badge label={copy.ics} tone="outline" palette={badgePalette} />
        <Text style={styles.urlLabel}>{copy.subscription}</Text>
      </View> : null}
      {exportUrl ? <TextInput
        editable={false}
        numberOfLines={1}
        value={exportUrl}
        accessibilityLabel={copy.subscription}
        style={styles.urlText} />
        : <Text style={styles.sectionHelp}>{copy.unavailable}</Text>}
      {!embedded ? <View style={styles.urlActions}>
        {onCopyLink && exportUrl ? <Button
          label={copied ? copy.copied : copy.copy}
          tone={copied ? 'surface' : 'primary'}
          onPress={copyLink} /> : null}
        {onDownload && exportUrl ? <Button
          label={copy.download}
          tone="surface"
          onPress={() => onDownload(exportUrl)} /> : null}
      </View> : null}
    </View>
  </View>;
}

function OptionSwitch({ label, checked, onPress, styles }) {
  return <Pressable
    accessibilityRole="switch"
    accessibilityLabel={label}
    accessibilityState={{ checked }}
    onPress={onPress}
    style={({ pressed }) => [styles.option, pressed && styles.pressed]}>
    <Text style={styles.optionLabel}>{label}</Text>
    <View style={[styles.track, checked && styles.trackChecked]}>
      <View style={[styles.thumb, checked && styles.thumbChecked]} />
    </View>
  </Pressable>;
}

function createStyles(colors, wide, embedded) {
  const optionWidth = wide ? '32%' : '100%';
  return StyleSheet.create({
    linksStack: { gap: 20 },
    pickerTrigger: { borderWidth: 0, backgroundColor: 'transparent', paddingHorizontal: 0, paddingVertical: 0 },
    pickerValue: { color: colors.textSecondary, fontSize: 16 },
    pickerIndicator: { color: colors.textMuted, fontSize: 13, lineHeight: 8, textAlign: 'center' },
    card: embedded ? {
      gap: 12,
    } : {
      gap: 12,
      padding: 16,
      borderRadius: 10,
      backgroundColor: colors.surface,
      borderWidth: 1,
      borderColor: colors.border,
    },
    title: { color: colors.text, fontSize: 16, fontWeight: '500', lineHeight: 24 },
    help: { color: colors.textMuted, fontSize: 14, lineHeight: 20 },
    sectionHelp: { color: colors.textMuted, fontSize: 12, lineHeight: 16 },
    tabs: {
      flexDirection: 'row',
      alignSelf: 'flex-start',
      gap: 4,
      padding: 4,
      borderRadius: 8,
      backgroundColor: colors.surfaceStrong,
    },
    tab: {
      minHeight: 32,
      paddingHorizontal: 12,
      alignItems: 'center',
      justifyContent: 'center',
      borderRadius: 6,
    },
    tabSelected: { backgroundColor: colors.accentStrong },
    tabText: { color: colors.textSecondary, fontSize: 13, fontWeight: '600' },
    tabTextSelected: { color: colors.accentText },
    releaseSections: { gap: 16, marginTop: 4 },
    section: { gap: 12 },
    sectionTitle: { color: colors.textSecondary, fontSize: 14, lineHeight: 20, fontWeight: '600' },
    options: { flexDirection: 'row', flexWrap: 'wrap', gap: 12 },
    option: {
      width: optionWidth,
      minHeight: 44,
      flexDirection: 'row',
      alignItems: 'center',
      justifyContent: 'space-between',
      gap: 8,
      paddingHorizontal: 10,
      paddingVertical: 8,
      borderRadius: 8,
      backgroundColor: colors.surfaceStrong,
    },
    optionLabel: { flexShrink: 1, color: colors.textSecondary, fontSize: 13 },
    track: {
      width: 36,
      height: 20,
      borderRadius: 10,
      padding: 2,
      justifyContent: 'center',
      backgroundColor: colors.surfaceDim,
    },
    trackChecked: { backgroundColor: colors.accentStrong },
    thumb: {
      width: 16,
      height: 16,
      borderRadius: 8,
      backgroundColor: colors.textSecondary,
    },
    thumbChecked: { alignSelf: 'flex-end', backgroundColor: colors.accentText },
    urlBlock: {
      gap: 8,
      marginTop: 4,
      marginBottom: embedded ? 16 : 0,
      padding: 12,
      borderRadius: 8,
      backgroundColor: colors.surfaceDim,
    },
    urlHeader: { flexDirection: 'row', alignItems: 'center', gap: 6 },
    urlLabel: { color: colors.textSecondary, fontSize: 12, fontWeight: '600' },
    urlText: {
      color: colors.textSecondary,
      fontSize: 14,
      lineHeight: 20,
      paddingVertical: 8,
      paddingHorizontal: 0,
      fontFamily: 'monospace',
    },
    urlActions: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
    pressed: { opacity: 0.72 },
  });
}
