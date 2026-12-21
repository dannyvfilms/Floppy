import { uiLabels } from '../ui/uiText';
import React, { useMemo, useRef, useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, TextInput, View, useWindowDimensions } from 'react-native';
import { SelectField } from '../ui/SelectField';
import { TextField } from '../ui/TextField';
import { ToggleChip } from '../ui/ToggleChip';
import { DropdownBackItem, DropdownField, DropdownItem, DropdownMenu, DropdownSeparator } from '../ui/DropdownMenu';
import { Icon } from '../ui/Icon';
import { actionIcons } from '../ui/actionIcons';
import { Button } from '../ui/Button';
import { HomeColorInput } from './HomeColorInput';
import { HomeReorderList } from './HomeReorderList';
import {
  applyFilter, autoTitle, chooseSort, clearFilters, fieldSelectionLabel, filterMenuFields, filterPills, format,
  hasFilters, isOptionSelected, mediaSubviewLabel, newRow, nextTagMode, rowPlaceholder,
  savePayload, sortChoices,
} from './homeScreenModel';

const defaultPalette = {
  surface: '#27272a', surfaceStrong: '#3f3f46', surfaceMuted: '#52525b', surfaceHover: '#52525b',
  panel: '#2a2f35', rowBackground: '#242a31', pageBackground: '#18181b', editorBackground: '#1f242b',
  border: '#52525b', text: '#fafafa', textSecondary: '#d4d4d8', textMuted: '#a1a1aa',
  accent: '#6366f1', accentStrong: '#4f46e5', accentText: '#ffffff', danger: '#ef4444',
  success: '#4ade80', thumb: '#ffffff', radius: 6,
};

const defaultButtonPalette = {
  primary: { background: '#4f46e5', pressed: '#4338ca', hovered: '#4338ca', text: '#ffffff', border: 'transparent' },
  surface: { background: '#3f3f46', pressed: '#52525b', hovered: '#52525b', text: '#fafafa', border: '#3f3f46' },
  danger: { background: '#dc2626', pressed: '#b91c1c', hovered: '#b91c1c', text: '#ffffff', border: 'transparent' },
  radius: 6,
};

const defaultLabels = uiLabels({
  title: 'Home screen',
  copy: 'These are the rows on the home screen, in order. Drag to reorder, click to edit.',
  reorderRow: 'Reorder row',
  labelColor: 'label color', noRows: 'No Home rows configured yet.',
  rowName: 'Row name', allItems: 'All items', filter: 'Filter', sort: 'Sort', sortA11y: 'Sort: %s',
  all: 'All', active: 'Active', any: 'Any', none: 'None', back: 'Back', closeMenu: 'Close menu',
  searchField: 'Search %s...', displayLevel: 'Display level for %s', mediaTypes: 'Media types', noMedia: 'No media',
  library: 'Library', listRow: 'List / Smart List', recentlyUnrated: 'Recently Played - Not Rated',
  statusCount: '%s Statuses', tagCount: '%s Tags', typeCount: '%s Types', tags: 'Tags', notTagged: 'Not tagged',
  notTaggedPrefix: 'Not tagged ', or: ' or ', and: 'and', orMode: 'or', not: 'not', tagMode: 'Tag mode',
  showCaughtUp: 'Show Caught Up', hideCaughtUp: 'Hide Caught Up',
  hideCaughtUpHelp: 'Leave out shows you have watched up to the latest episode until the next one airs.',
  chooseList: 'Choose List', album: 'Album', artist: 'Artist', track: 'Track', allRecent: 'Album, artist, and track',
  recentUnrated: 'Recent unrated plays', deleteRow: 'Delete row',
  addRow: 'Add Row', libraryRow: 'Library Row', lastWatched: 'Last Watched', notYetRated: 'Not Yet Rated', upNext: 'Up Next',
  recentlyPlayed: 'Recently Played Row', addList: 'Add List',
  listSelection: 'List Selection',
  listHelp: 'Search your owned and collaborator lists. Smart lists are included here too.',
  searchLists: 'Search lists and smart lists', selected: 'Selected:', noList: 'No list selected yet',
  smartList: 'Smart list', manualList: 'Manual list',
  mediaTypeHeaders: 'Media Type Headers',
  mediaTypeHeadersHelp: 'Show the media type above each run of Home rows of the same type. When rows of different types are interleaved, the header appears again where the type changes.',
  labelColors: 'Label colors',
  mediaTypeLabels: 'Media Type Labels', mediaTypeLabelsHelp: 'Show labels on posters in Home rows that mix media types.',
  labelAppearance: 'Label appearance', save: 'Save Home Screen', apply: 'Apply',
  colorError: 'Enter a six-digit hex color.', saveError: 'Check the highlighted rows and try again.',
  listError: 'Choose a list for each List row.',
});

const MENU_WIDTHS = { filter: 240, sort: 192, recent: 224, add: 208, addList: 208 };
const CARET_DOWN = { viewBox: '0 0 20 20', root: { fill: 'currentColor' }, children: [{ tag: 'path', attrs: { d: 'M10 14 L4.5 7 H15.5 Z' }, children: [] }] };
const caret = d => ({ ...CARET_DOWN, children: [{ tag: 'path', attrs: { d }, children: [] }] });
const SORT_ASC = caret('M10 5 L16 15 H4 Z');
const SORT_DESC = caret('M10 15 L4 5 H16 Z');

/**
 * Home screen row editor for web and the app. The caller owns the values,
 * transport and persistence: `searchLists(mediaType, query)` finds lists and
 * `onExpandSection(mediaType)` loads that media type's filter fields.
 *
 * Rows are one flat, globally ordered list (#2356): each row carries its own
 * media type, rows of different types can interleave, and Add Row / Add List
 * live at the page level — the media type (and row kind) is chosen while
 * creating. `mediaTypes` is the per-media-type metadata (label, icon, sort
 * choices, label colour) used to draw and edit rows of that type; the model
 * helpers take it as their `section` argument.
 */
export function HomeScreenEditor({
  dragIcon = actionIcons.grip,
  rows = [],
  mediaTypes = [],
  mediaTypeChipStyles = [],
  showMediaTypeHeaders = false,
  mediaTypeChipsEnabled = false,
  mediaTypeChipStyle,
  onChange,
  onSave,
  onExpandSection,
  searchLists,
  labels,
  palette = {},
  buttonPalette = {},
  disabled = false,
}) {
  const copy = { ...defaultLabels, ...labels };
  const colors = { ...defaultPalette, ...palette };
  // One corner radius for every box, as the web theme sets it.
  const styles = useMemo(() => makeStyles(colors.radius), [colors.radius]);
  // The web page frames settings with a stronger rule than its fields.
  const frame = colors.strongBorder || colors.border;
  // Same breakpoint the web page used: below it the row controls become chips under the name.
  const compact = useWindowDimensions().width < 1024;
  const values = {
    rows,
    mediaTypes,
    showMediaTypeHeaders: Boolean(showMediaTypeHeaders),
    mediaTypeChipsEnabled: Boolean(mediaTypeChipsEnabled),
    mediaTypeChipStyle: mediaTypeChipStyle || mediaTypeChipStyles[0]?.value || '',
  };
  const [listEditors, setListEditors] = useState({});
  // One menu (or list suggestion popup) is open on the page at a time.
  const [menu, setMenu] = useState(null);
  const [level, setLevel] = useState('root');
  const [search, setSearch] = useState('');
  const [suggest, setSuggest] = useState(null);
  const [listQueries, setListQueries] = useState({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const triggers = useRef({});
  const returnFocus = useRef(null);
  const searchRun = useRef(0);
  const blurTimer = useRef(null);
  const nextRowId = useRef(0);

  // The metadata entry for a media type, standing in for the old section.
  function sectionFor(mediaType) {
    return mediaTypes.find(entry => entry.media_type === mediaType)
      || { media_type: mediaType, label: mediaType, sort_choices: {}, filter_fields: [] };
  }

  function update(nextRows, next = {}) {
    setError('');
    onChange?.({ ...values, ...next, rows: nextRows });
  }

  function updateMediaType(mediaType, mutate) {
    setError('');
    onChange?.({
      ...values,
      mediaTypes: mediaTypes.map(entry => {
        if (entry.media_type !== mediaType) return entry;
        const copyOfEntry = { ...entry };
        mutate(copyOfEntry);
        return copyOfEntry;
      }),
    });
  }

  function updateRow(clientId, mutate) {
    update(rows.map(row => {
      if (row.client_id !== clientId) return row;
      const copyOfRow = { ...row, filters: { ...(row.filters || {}) } };
      mutate(copyOfRow, sectionFor(row.media_type));
      return copyOfRow;
    }));
  }

  function move(items, from, to) {
    const next = [...items];
    next.splice(to, 0, next.splice(from, 1)[0]);
    return next;
  }

  function closeMenu() {
    setMenu(null);
    setLevel('root');
    setSearch('');
    setSuggest(null);
  }

  function openMenu(key, info) {
    closeMenu();
    returnFocus.current = null;
    const node = triggers.current[key];
    if (node?.measureInWindow) node.measureInWindow((x, y, width, height) => setMenu({ ...info, key, anchor: { x, y, width, height } }));
    else setMenu({ ...info, key, anchor: null });
  }

  function addRow(mediaType, type) {
    nextRowId.current += 1;
    const clientId = `new-row-${Date.now()}-${nextRowId.current}`;
    const section = sectionFor(mediaType);
    if (type === 'recently_unrated'
      && rows.some(row => row.media_type === mediaType && row.row_type === 'recently_unrated')) return;
    update([...rows, newRow(section, type, clientId, copy)]);
    onExpandSection?.(mediaType);
    if (type === 'custom_list') setListEditors(current => ({ ...current, [clientId]: true }));
  }

  function removeRow(clientId) {
    closeMenu();
    update(rows.filter(row => row.client_id !== clientId));
  }

  async function findLists(section, row, query) {
    // Coming back to the field cancels the pending close from leaving it.
    clearTimeout(blurTimer.current);
    setListQueries(current => ({ ...current, [row.client_id]: query }));
    const run = searchRun.current += 1;
    const term = query.trim();
    let results = [];
    if (term && searchLists) {
      try {
        results = await searchLists(section.media_type, term);
      } catch {
        results = [];
      }
    }
    // A slower, older search must not replace a newer one.
    if (run === searchRun.current) setSuggest({ clientId: row.client_id, results: results || [] });
  }

  function chooseList(section, row, result) {
    updateRow(row.client_id, entry => {
      entry.custom_list_id = result.id;
      entry.custom_list_name = result.name;
    });
    setListQueries(current => ({ ...current, [row.client_id]: result.name }));
    setSuggest(null);
  }

  async function save() {
    if (saving || disabled) return;
    closeMenu();
    if (rows.some(row => row.row_type === 'custom_list' && !row.custom_list_id)) {
      setError(copy.listError);
      return;
    }
    setSaving(true);
    try {
      await onSave?.({ values, payload: savePayload(rows) });
    } catch (reason) {
      setError(reason?.message || copy.saveError);
    } finally {
      setSaving(false);
    }
  }

  const chipLook = compact && { borderWidth: 1, borderColor: colors.border, backgroundColor: colors.panel, paddingVertical: 4 };

  function chip(key, label, { icon = CARET_DOWN, onPress, expandedState, pressedState, hint, accessibilityLabel }) {
    return <Pressable ref={node => { triggers.current[key] = node; }} accessibilityRole="button"
      accessibilityLabel={accessibilityLabel || label} accessibilityHint={hint}
      aria-expanded={expandedState} aria-pressed={pressedState}
      accessibilityState={{ disabled, expanded: expandedState }} disabled={disabled} onPress={onPress}
      style={({ hovered, pressed }) => [styles.chip, chipLook, (hovered || pressed) && { backgroundColor: colors.surfaceHover }]}>
      <Text numberOfLines={1} style={[styles.chipText, !compact && styles.chipTextWide, { color: colors.textSecondary }]}>{label}</Text>
      {icon ? <Icon spec={icon} color={colors.textSecondary} size={16} /> : null}
    </Pressable>;
  }

  function menuChip(section, row, kind, label, options) {
    const key = `${row.client_id}:${kind}`;
    return chip(key, label, {
      ...options,
      expandedState: menu?.key === key,
      onPress: () => {
        if (menu?.key === key) { closeMenu(); return; }
        // Filter fields load lazily for the row's media type, as they did when a section opened.
        if (kind === 'filter') onExpandSection?.(section.media_type);
        openMenu(key, { kind, mediaType: section.media_type, clientId: row.client_id });
      },
    });
  }

  const switchPalette = { ...colors, surfaceMuted: colors.switchOff || colors.surfaceMuted, pageCards: true };

  const recentChoices = [
    { value: 'album', label: copy.album },
    { value: 'artist', label: copy.artist },
    { value: 'track', label: copy.track },
    { value: 'all', label: copy.allRecent },
  ];

  function renderControls(section, row) {
    const sortLabel = sortChoices(section, row).find(choice => choice.value === row.sort_by)?.label || copy.sort;
    return <>
      {row.row_type === 'library_query' ? menuChip(section, row, 'filter', copy.filter) : null}
      {row.row_type !== 'recently_unrated' ? menuChip(section, row, 'sort', sortLabel, {
        icon: row.direction === 'asc' ? SORT_ASC : SORT_DESC,
        accessibilityLabel: format(copy.sortA11y, sortLabel),
      }) : null}
      {row.row_type === 'up_next' ? chip(`${row.client_id}:caughtUp`, row.hide_caught_up === true ? copy.hideCaughtUp : copy.showCaughtUp, {
        icon: null,
        hint: copy.hideCaughtUpHelp,
        pressedState: row.hide_caught_up === true,
        onPress: () => { closeMenu(); updateRow(row.client_id, entry => { entry.hide_caught_up = entry.hide_caught_up !== true; }); },
      }) : null}
      {row.row_type === 'custom_list' ? chip(`${row.client_id}:choose`, row.custom_list_name || copy.chooseList, {
        expandedState: Boolean(listEditors[row.client_id]),
        onPress: () => { closeMenu(); setListEditors(current => ({ ...current, [row.client_id]: !current[row.client_id] })); },
      }) : null}
      {row.row_type === 'recently_unrated' && section.media_type === 'music'
        ? menuChip(section, row, 'recent', recentChoices.find(choice => choice.value === (row.recent_show || 'album'))?.label || copy.album) : null}
      {row.row_type === 'recently_unrated' && section.media_type !== 'music'
        ? <Text style={[styles.chipText, styles.staticChip, { color: colors.textSecondary }]}>{copy.recentUnrated}</Text> : null}
    </>;
  }

  function renderListEditor(section, row) {
    const open = suggest?.clientId === row.client_id && suggest.results.length > 0;
    return <View style={[styles.listEditor, { backgroundColor: colors.editorBackground, borderTopColor: colors.surfaceStrong }]}>
      <Text role="heading" aria-level={5} style={[styles.panelTitle, { color: colors.text }]}>{copy.listSelection}</Text>
      <Text style={[styles.body, { color: colors.textMuted }]}>{copy.listHelp}</Text>
      <TextField label={copy.searchLists} labelHidden placeholder={copy.searchLists}
        disabled={disabled} palette={colors} value={listQueries[row.client_id] ?? row.custom_list_name ?? ''}
        onChangeText={text => findLists(section, row, text)}
        inputProps={{
          onFocus: () => { setMenu(null); findLists(section, row, listQueries[row.client_id] || ''); },
          onBlur: () => {
            // Leave time for the suggestion press. A modal can move focus
            // twice, so keep only one timer for the next search to cancel.
            clearTimeout(blurTimer.current);
            blurTimer.current = setTimeout(() => setSuggest(current =>
              current?.clientId === row.client_id ? null : current), 200);
          },
          onKeyPress: event => { if (event.nativeEvent.key === 'Escape') setSuggest(null); },
        }}
        inputStyle={[styles.field, { color: colors.text, borderColor: colors.surfaceHover, backgroundColor: colors.panel }]} />
      {open ? <View style={[styles.suggestions, { borderColor: colors.surfaceHover, backgroundColor: colors.panel }]}>
        {suggest.results.map(result => <Pressable key={result.id} accessibilityRole="button"
          onPress={() => chooseList(section, row, result)}
          style={({ hovered, pressed }) => [styles.suggestion, (hovered || pressed) && { backgroundColor: colors.surfaceStrong }]}>
          <Text style={[styles.body, { color: colors.text, fontWeight: '500' }]}>{result.name}</Text>
          <Text style={[styles.small, { color: colors.textMuted }]}>{result.is_smart ? copy.smartList : copy.manualList}</Text>
        </Pressable>)}
      </View> : null}
      <View style={[styles.selected, { borderColor: colors.border, backgroundColor: colors.panel }]}>
        <Text style={[styles.body, { color: colors.textSecondary }]}>
          <Text style={{ color: colors.textMuted }}>{copy.selected} </Text>{row.custom_list_name || copy.noList}
        </Text>
      </View>
    </View>;
  }

  function renderRow(row, index, handle) {
    const section = sectionFor(row.media_type);
    const pills = filterPills(section, row, copy);
    const trash = <Pressable accessibilityRole="button" accessibilityLabel={copy.deleteRow} disabled={disabled}
      testID="home-nodrag"
      onPress={() => removeRow(row.client_id)}
      style={({ hovered, pressed }) => [styles.iconButton, (hovered || pressed) && { backgroundColor: colors.surfaceStrong }]}>
      {({ hovered }) => <Icon spec={actionIcons.trash} color={hovered ? colors.danger : colors.trashIcon || colors.textMuted} size={20} />}
    </Pressable>;
    return <View testID="home-row" style={index > 0 && { borderTopWidth: 1, borderTopColor: colors.surfaceStrong }}>
      <View testID="home-drag-row" style={[styles.rowBody, compact && styles.rowBodyCompact, { backgroundColor: colors.rowBackground }]}>
        <View style={styles.rowLine}>
          {handle}
          <View style={[styles.rowTitle, compact && styles.rowTitleCompact]}>
            <View style={styles.mediaTypeLine}>
              {section.icon ? <Icon spec={section.icon} color={colors.sectionIcon || colors.textMuted} size={14} /> : null}
              <Text style={[styles.small, { color: colors.textMuted }]}>{section.label || row.media_type}</Text>
            </View>
            <TextInput accessibilityLabel={copy.rowName} maxLength={100} editable={!disabled}
              value={row.custom_title || ''} placeholder={rowPlaceholder(section, row, copy)} placeholderTextColor={colors.textMuted}
              onChangeText={text => updateRow(row.client_id, entry => { entry.custom_title = text; })}
              onFocus={closeMenu}
              style={[styles.rowInput, { color: colors.text, borderColor: colors.surfaceHover }]} />
            {row.row_type === 'library_query' ? <View style={styles.pills}>
              {pills.length ? pills.map(pill => <Text key={pill.key} style={[styles.pill, { backgroundColor: colors.surfaceStrong, color: colors.textSecondary }]}>
                <Text style={{ color: colors.textMuted }}>{pill.label}: </Text>{pill.value}
              </Text>) : <Text style={[styles.small, { color: colors.textMuted }]}>{copy.allItems}</Text>}
            </View> : null}
          </View>
          {compact ? <>
            {trash}
            <View testID="home-nodrag" style={styles.compactControls}>{renderControls(section, row)}</View>
          </> : <View testID="home-nodrag" style={styles.controls}>{renderControls(section, row)}{trash}</View>}
        </View>
      </View>
      {row.row_type === 'custom_list' && (listEditors[row.client_id] ?? !row.id) ? renderListEditor(section, row) : null}
    </View>;
  }


  // The open menu's media type and row are looked up each render, so its ticks follow the values.
  const menuSection = menu?.mediaType ? sectionFor(menu.mediaType) : null;
  const menuRow = menu && rows.find(row => row.client_id === menu.clientId);
  const fields = menu?.kind === 'filter' && menuSection ? filterMenuFields(menuSection) : [];
  const field = fields.find(entry => entry.key === level);

  function goTo(next, focusKey = null) {
    returnFocus.current = focusKey;
    setLevel(next);
    setSearch('');
  }
  const focusWhen = key => node => { if (node && returnFocus.current === key) { returnFocus.current = null; node.focus?.(); } };
  const backFromLevel = () => goTo(field.parent || 'root', field.parent ? `family:${field.key.split(':')[1]}` : `field:${field.key}`);

  function choice(key, label, selected, onPress) {
    return <Pressable key={key} accessibilityRole="menuitem" accessibilityLabel={label} aria-pressed={selected}
      accessibilityState={{ selected }} onPress={onPress}
      style={({ hovered, pressed }) => [styles.choice, selected ? { backgroundColor: colors.accentStrong }
        : (hovered || pressed) && { backgroundColor: colors.surfaceHover }]}>
      <Text style={[styles.body, { color: selected ? colors.accentText : colors.textSecondary }, selected && { fontWeight: '500' }]}>{label}</Text>
    </Pressable>;
  }

  function renderFilterMenu() {
    const apply = (key, value) => {
      let back = false;
      updateRow(menu.clientId, row => { back = applyFilter(row, key, value); });
      // A completed single-value choice returns to the field list, where the
      // active conditions stay visible and another can be added or changed;
      // multi-value levels stay open for more toggles.
      if (back) goTo('root');
    };
    if (!field) {
      return <>
        <DropdownItem label={copy.all} palette={colors} detail={hasFilters(menuSection, menuRow, copy) ? undefined : copy.active}
          onPress={() => { updateRow(menu.clientId, (row, section) => clearFilters(section, row)); closeMenu(); }} />
        <DropdownSeparator palette={colors} />
        {fields.filter(entry => !entry.parent).map(entry => <View key={entry.key} style={styles.menuRow}>
          <Pressable ref={focusWhen(`field:${entry.key}`)} accessibilityRole="button" accessibilityLabel={entry.label}
            onPress={() => goTo(entry.key)}
            style={({ hovered, pressed }) => [styles.fieldRow, (hovered || pressed) && { backgroundColor: colors.surfaceHover }]}>
            <Text style={[styles.body, { color: colors.textSecondary }]}>{entry.label}</Text>
            <Text numberOfLines={1} style={[styles.small, styles.detail, { color: colors.textMuted }]}>{fieldSelectionLabel(menuSection, menuRow, entry.key, copy)}</Text>
            <Icon spec={actionIcons.chevronRight} color={colors.textMuted} size={14} />
          </Pressable>
        </View>)}
      </>;
    }
    const term = search.trim().toLowerCase();
    const options = (field.options || []).filter(option => !term
      || String(option.label).toLowerCase().includes(term) || String(option.value).toLowerCase().includes(term));
    return <>
      <View style={styles.menuRow}>
        <View style={styles.grow}><DropdownBackItem label={copy.back} palette={colors} onPress={backFromLevel} /></View>
        <Text style={[styles.small, { color: colors.textMuted }]}>{field.label}</Text>
        {field.key === 'tag' ? <Pressable accessibilityRole="button" accessibilityLabel={copy.tagMode}
          onPress={() => updateRow(menu.clientId, row => { row.filters.tag_mode = nextTagMode(row.filters.tag_mode); })}
          style={[styles.tagMode, { borderColor: colors.border }]}>
          <Text style={[styles.small, { color: colors.accent, textTransform: 'uppercase' }]}>
            {{ and: copy.and, or: copy.orMode, not: copy.not }[menuRow.filters?.tag_mode || 'or']}
          </Text>
        </Pressable> : null}
      </View>
      <DropdownSeparator palette={colors} />
      {(field.options || []).length > 8 ? <DropdownField palette={colors} value={search} onChangeText={setSearch}
        accessibilityLabel={format(copy.searchField, field.label.toLowerCase())}
        placeholder={format(copy.searchField, field.label.toLowerCase())} /> : null}
      {options.map(option => {
        const selected = isOptionSelected(menuRow, field.key, option.value);
        return <View key={`${field.key}-${option.value}`} style={styles.menuRow}>
          <Pressable accessibilityRole="menuitem" accessibilityLabel={option.label} aria-pressed={selected}
            accessibilityState={{ selected }} onPress={() => apply(field.key, option.value)}
            style={({ hovered, pressed }) => [styles.fieldRow, (hovered || pressed) && { backgroundColor: colors.surfaceHover }]}>
            <Text numberOfLines={1} style={[styles.body, { color: colors.textSecondary, flexShrink: 1 }]}>{option.label}</Text>
            <Text numberOfLines={1} style={[styles.small, styles.detail, { color: colors.textMuted }]}>{option.subviews?.length ? mediaSubviewLabel(menuRow, option) : ''}</Text>
            {selected ? <Icon spec={actionIcons.check} color={colors.success} size={16} /> : null}
          </Pressable>
          {option.subviews?.length ? <Pressable ref={focusWhen(`family:${option.value}`)} accessibilityRole="button"
            accessibilityLabel={format(copy.displayLevel, option.label)} onPress={() => goTo(`media_subview:${option.value}`)}
            style={({ hovered }) => [styles.familyArrow, hovered && { backgroundColor: colors.surfaceHover }]}>
            <Icon spec={actionIcons.chevronRight} color={colors.textSecondary} size={14} />
          </Pressable> : null}
        </View>;
      })}
    </>;
  }

  // The page-level Add Row / Add List menus: first the media type, then (for
  // a row) the kind of row to add for that type.
  function renderAddMenu() {
    const typeItem = entry => <DropdownItem key={entry.media_type} label={entry.label || entry.media_type} palette={colors}
      icon={entry.icon ? <Icon spec={entry.icon} color={colors.textSecondary} size={16} /> : null}
      onPress={() => {
        if (menu.kind === 'addList') { closeMenu(); addRow(entry.media_type, 'custom_list'); }
        else goTo(`add:${entry.media_type}`);
      }} />;
    const choices = menu.kind === 'addList'
      ? mediaTypes.filter(entry => entry.media_type !== 'all')
      : mediaTypes;
    if (menu.kind !== 'add' || !level.startsWith('add:')) {
      return <>{choices.map(typeItem)}</>;
    }
    const mediaType = level.slice(4);
    const entry = sectionFor(mediaType);
    const families = entry.available_media_types || [];
    const item = (type, label, icon, itemDisabled) => <DropdownItem label={label} palette={colors} disabled={itemDisabled}
      icon={<Icon spec={icon} color={colors.textSecondary} size={16} />}
      onPress={() => { closeMenu(); addRow(mediaType, type); }} />;
    return <>
      <View style={styles.menuRow}>
        <View style={styles.grow}><DropdownBackItem label={copy.back} palette={colors} onPress={() => goTo('root')} /></View>
        <Text style={[styles.small, { color: colors.textMuted }]}>{entry.label || mediaType}</Text>
      </View>
      <DropdownSeparator palette={colors} />
      {item('library_query', copy.libraryRow, actionIcons.plus)}
      {mediaType === 'all' && families.some(type => ['movie', 'tv'].includes(type)) ? item('last_watched', copy.lastWatched, actionIcons.history) : null}
      {mediaType === 'all' && families.some(type => ['movie', 'tv'].includes(type)) ? item('not_yet_rated', copy.notYetRated, actionIcons.star) : null}
      {mediaType === 'tv' || (mediaType === 'all' && families.includes('tv')) ? item('up_next', copy.upNext, actionIcons.play) : null}
      {mediaType !== 'all' ? item('recently_unrated', copy.recentlyPlayed, actionIcons.history,
        rows.some(row => row.media_type === mediaType && row.row_type === 'recently_unrated')) : null}
    </>;
  }

  function renderMenu() {
    if (!menu) return null;
    if (menu.kind === 'add' || menu.kind === 'addList') return renderAddMenu();
    if (!menuSection) return null;
    if (!menuRow) return null;
    if (menu.kind === 'filter') return renderFilterMenu();
    if (menu.kind === 'sort') {
      return sortChoices(menuSection, menuRow).map(option => choice(option.value, option.label, menuRow.sort_by === option.value, () => {
        updateRow(menu.clientId, row => chooseSort(row, option.value));
        closeMenu();
      }));
    }
    return recentChoices.map(option => choice(option.value, option.label, (menuRow.recent_show || 'album') === option.value, () => {
      updateRow(menu.clientId, row => { row.recent_show = option.value; });
      closeMenu();
    }));
  }

  const addRowKey = 'add:row';
  const addListKey = 'add:list';
  const addButton = (key, kind, label, icon) => <Pressable ref={node => { triggers.current[key] = node; }}
    accessibilityRole="button" accessibilityLabel={label}
    aria-expanded={menu?.key === key} accessibilityState={{ expanded: menu?.key === key, disabled }} disabled={disabled}
    onPress={() => (menu?.key === key ? closeMenu() : openMenu(key, { kind }))}
    style={({ hovered }) => [styles.addButton, { borderColor: colors.border, backgroundColor: hovered ? colors.surfaceMuted : colors.panel }]}>
    <Icon spec={icon} color={colors.textSecondary} size={16} />
    <Text style={[styles.addText, { color: colors.textSecondary }]}>{label}</Text>
  </Pressable>;

  return <View style={[styles.card, { backgroundColor: colors.surface }]}>
    {copy.copy ? <Text style={[styles.body, { color: colors.textMuted }]}>{copy.copy}</Text> : null}
    <View style={styles.addButtons}>
      {addButton(addRowKey, 'add', copy.addRow, actionIcons.plus)}
      {mediaTypes.some(entry => entry.media_type !== 'all')
        ? addButton(addListKey, 'addList', copy.addList, actionIcons.list) : null}
    </View>
    {!rows.length ? <View style={[styles.empty, { borderColor: frame, backgroundColor: colors.panel }]}>
      <Text style={[styles.body, { color: colors.textMuted }]}>{copy.noRows}</Text>
    </View> : <View style={[styles.rows, { borderColor: colors.border }]}>
      <HomeReorderList items={rows} keyForItem={row => row.client_id}
        labelForItem={row => row.custom_title || autoTitle(sectionFor(row.media_type), row, copy)}
        handleName="row" handleLabel={copy.reorderRow} icon={dragIcon}
        handleStyle={[styles.rowHandle, { borderColor: colors.surfaceHover, backgroundColor: colors.pageBackground }]} palette={colors} disabled={disabled || saving}
        onDragStart={closeMenu}
        onMove={(from, to) => update(move(rows, from, to))}
        renderItem={(row, rowIndex, rowHandle) => renderRow(row, rowIndex, rowHandle)} />
    </View>}

    <View style={styles.globals}>
      <View style={[styles.global, { borderColor: frame, backgroundColor: colors.panel }]}>
        <ToggleChip value={values.showMediaTypeHeaders} label={copy.mediaTypeHeaders} help={copy.mediaTypeHeadersHelp}
          disabled={disabled} palette={switchPalette} onChange={next => update(rows, { showMediaTypeHeaders: next })} />
      </View>
      <View style={[styles.global, { borderColor: frame, backgroundColor: colors.panel }]}>
        <ToggleChip value={values.mediaTypeChipsEnabled} label={copy.mediaTypeLabels} help={copy.mediaTypeLabelsHelp}
          disabled={disabled} palette={switchPalette} onChange={next => update(rows, { mediaTypeChipsEnabled: next })} />
        {mediaTypeChipStyles.length ? <SelectField popover iconChevron id="home-chip-style" label={copy.labelAppearance}
          options={mediaTypeChipStyles} value={values.mediaTypeChipStyle} disabled={disabled}
          palette={{ ...colors, surface: colors.pageBackground }}
          onChange={event => update(rows, { mediaTypeChipStyle: event.target.value })} /> : null}
      </View>
      {mediaTypes.some(entry => entry.media_type_chip_color) ? <View style={[styles.global, { borderColor: frame, backgroundColor: colors.panel }]}>
        <Text style={[styles.body, { color: colors.text, fontWeight: '500' }]}>{copy.labelColors}</Text>
        <View style={styles.labelColors}>
          {mediaTypes.filter(entry => entry.media_type_chip_color).map(entry => <View key={entry.media_type} style={styles.labelColor}>
            <View style={[styles.swatch, { borderColor: colors.surfaceHover, backgroundColor: colors.pageBackground }]}>
              <HomeColorInput value={entry.media_type_chip_color} label={`${entry.label} ${copy.labelColor}`}
                disabled={disabled} labels={copy} palette={colors} buttonPalette={buttonPalette}
                onChange={next => updateMediaType(entry.media_type, target => { target.media_type_chip_color = next; })} />
            </View>
            <Text numberOfLines={1} style={[styles.small, { color: colors.textMuted }]}>{entry.label}</Text>
          </View>)}
        </View>
      </View> : null}
    </View>

    <View style={styles.saveRow}>
      {error ? <Text accessibilityRole="alert" style={[styles.body, { color: colors.danger }]}>{error}</Text> : null}
      <Button label={copy.save} busy={saving} disabled={saving || disabled} onPress={save} icon={actionIcons.save}
        palette={{ ...defaultButtonPalette, radius: colors.radius, ...buttonPalette }} size="md" />
    </View>

    <DropdownMenu open={Boolean(menu)} anchor={menu?.anchor} palette={{ ...colors, surface: colors.surfaceStrong }}
      closeLabel={copy.closeMenu} onClose={closeMenu}
      onRequestClose={menu?.kind === 'add' && level.startsWith('add:') ? () => goTo('root') : (field ? backFromLevel : closeMenu)}
      align={menu?.kind === 'add' || menu?.kind === 'addList' ? 'start' : 'end'} preferredWidth={MENU_WIDTHS[menu?.kind] || 208}
      estimatedHeight={menu?.kind === 'filter' ? 360 : 200}>
      <ScrollView keyboardShouldPersistTaps="handled">{renderMenu()}</ScrollView>
    </DropdownMenu>
  </View>;
}

const makeStyles = radius => StyleSheet.create({
  card: { borderRadius: radius, padding: 24, gap: 16 },
  grow: { flexGrow: 1, flexShrink: 1, minWidth: 0 },
  body: { fontSize: 14, lineHeight: 20 },
  small: { fontSize: 12, lineHeight: 16 },
  mediaTypeLine: { flexDirection: 'row', alignItems: 'center', gap: 4 },
  swatch: { borderWidth: 1, borderRadius: radius },
  labelColors: { flexDirection: 'row', flexWrap: 'wrap', gap: 12 },
  labelColor: { alignItems: 'center', gap: 4, maxWidth: 96 },
  empty: { borderWidth: 1, borderStyle: 'dashed', borderRadius: radius, paddingHorizontal: 16, paddingVertical: 20 },
  rows: { borderWidth: 1, borderRadius: radius, overflow: 'hidden' },
  rowHandle: { width: 32, height: 32, borderWidth: 1, borderRadius: radius },
  rowBody: { paddingHorizontal: 12 },
  rowBodyCompact: { paddingVertical: 4 },
  rowLine: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 8 },
  rowTitle: { flexGrow: 1, flexShrink: 1, flexBasis: 192, minWidth: 0, paddingVertical: 6, gap: 4 },
  rowTitleCompact: { flexBasis: 120 },
  rowInput: { borderWidth: 1, borderRadius: radius, paddingHorizontal: 4, paddingVertical: 1, fontSize: 14, fontWeight: '500', minWidth: 0, marginHorizontal: -4 },
  pills: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 4 },
  pill: { borderRadius: radius, paddingHorizontal: 8, paddingVertical: 2, fontSize: 12, lineHeight: 16, overflow: 'hidden' },
  controls: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'flex-end', gap: 4, marginLeft: 'auto', flexShrink: 1 },
  compactControls: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 8, width: '100%', paddingBottom: 4 },
  chip: { flexDirection: 'row', alignItems: 'center', gap: 6, borderRadius: radius, paddingHorizontal: 8, paddingVertical: 8, maxWidth: '100%' },
  chipText: { fontSize: 14, lineHeight: 20, flexShrink: 1 },
  chipTextWide: { fontSize: 16, lineHeight: 24 },
  staticChip: { padding: 8 },
  iconButton: { width: 32, height: 32, borderRadius: radius, alignItems: 'center', justifyContent: 'center' },
  listEditor: { borderTopWidth: 1, paddingHorizontal: 16, paddingVertical: 16, gap: 8 },
  panelTitle: { fontSize: 14, fontWeight: '600' },
  field: { borderWidth: 1, borderRadius: radius, paddingHorizontal: 12, paddingVertical: 8, fontSize: 14 },
  suggestions: { borderWidth: 1, borderRadius: radius, overflow: 'hidden' },
  suggestion: { paddingHorizontal: 12, paddingVertical: 8 },
  selected: { borderWidth: 1, borderRadius: radius, paddingHorizontal: 12, paddingVertical: 8 },
  addButtons: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  addButton: { flexDirection: 'row', alignItems: 'center', gap: 8, borderWidth: 1, borderRadius: radius, paddingHorizontal: 12, paddingVertical: 8 },
  addText: { fontSize: 14, fontWeight: '500' },
  globals: { flexDirection: 'row', flexWrap: 'wrap', gap: 12, marginTop: 8 },
  global: { flexGrow: 1, flexBasis: 240, borderWidth: 1, borderRadius: radius, padding: 12, gap: 12 },
  saveRow: { alignItems: 'flex-end', gap: 8, marginTop: 8 },
  choice: { paddingHorizontal: 16, paddingVertical: 8 },
  menuRow: { flexDirection: 'row', alignItems: 'center' },
  fieldRow: { flexDirection: 'row', alignItems: 'center', gap: 8, flexGrow: 1, flexShrink: 1, minWidth: 0, paddingHorizontal: 16, paddingVertical: 8 },
  detail: { marginLeft: 'auto', maxWidth: 128 },
  familyArrow: { padding: 8, marginRight: 8, borderRadius: radius },
  tagMode: { borderWidth: 1, borderRadius: radius, paddingHorizontal: 8, paddingVertical: 2, marginRight: 12, marginLeft: 8 },
});
