import { uiLabels } from './uiText';
import React, { useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View, useColorScheme } from 'react-native';
import { Button } from './Button';
import { Tooltip } from './controls/Tooltip';
import { SelectField } from './SelectField';
import { SettingsCard } from '../settings/SettingsCard';
import { Chip } from '../settings/Chip';
import { DisclosureRow, GroupBody, GroupedRow, RowGroup } from './GroupedRows';
import { isLightTheme, toneText } from '../settings/statusTones';
import { themePalette } from './themePalette';

const defaultPalette = themePalette([
  'background', 'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'text', 'textSecondary', 'textMuted',
  'accent', 'accentStrong', 'danger', 'warning', 'success', 'badgeBorder', 'badgeBackground', 'badgeText',
  'badgeHover',
], {
  radius: 6,
});

const defaultLabels = uiLabels({
  showSteps: 'Show steps',
  hideSteps: 'Hide steps',
  copy: 'Copy',
  copied: 'Copied',
  copyFailed: 'Could not copy',
  close: 'Close',
  method: 'Method',
});

function badgePalette(colors, tone) {
  if (tone === 'warning') return { ...colors, badgeBorder: colors.warning, badgeBackground: 'rgba(245, 158, 11, 0.15)', badgeText: toneText(colors, 'warning') };
  if (tone === 'success') return { ...colors, badgeBorder: colors.success, badgeBackground: 'rgba(16, 185, 129, 0.15)', badgeText: toneText(colors, 'success') };
  if (tone === 'info') return { ...colors, badgeBorder: colors.accent, badgeBackground: 'rgba(99, 102, 241, 0.15)', badgeText: toneText(colors, 'info') };
  return { ...colors, badgeBackground: colors.surfaceStrong };
}

function copyLabel(labels, state) {
  return state === 'copied' ? labels.copied : state === 'error' ? labels.copyFailed : labels.copy;
}

/** One value to paste elsewhere: its name, the value in a box, Copy beside it. */
function CopyValue({ value, label, name, colors, labels, state, onCopy, boxed = true }) {
  return <View style={styles.field}>
    {name ? <Text style={boxed ? [styles.label, { color: colors.textMuted }] : [styles.rowTitle, { color: colors.text }]}>{name}</Text> : null}
    <View style={boxed ? [styles.copyRow, { backgroundColor: colors.surface, borderColor: colors.border }] : styles.copyPlain}>
      <Text selectable style={[styles.code, styles.codeBlock, { color: colors.text }]}>{value}</Text>
      <Button label={copyLabel(labels, state)} tone="surface" size="sm" width="auto"
        accessibilityLabel={label ? `${labels.copy} ${label}` : labels.copy}
        busy={state === 'copying'} onPress={() => onCopy(value)} />
    </View>
  </View>;
}

/** A pasteable template, with Copy in its header so it never trails the block. */
function PreBlock({ text, colors, labels, state, onCopy }) {
  const kind = text.trim().startsWith('{') ? 'JSON' : '';
  return <View style={[styles.preBlock, { backgroundColor: colors.surface, borderColor: colors.border }]}>
    <View style={[styles.preHeader, { borderBottomColor: colors.border }]}>
      <Text style={[styles.label, { color: colors.textMuted }]}>{kind}</Text>
      <Button label={copyLabel(labels, state)} tone="surface" size="sm" width="auto"
        busy={state === 'copying'} onPress={() => onCopy(text)} />
    </View>
    <ScrollView style={styles.pre} nestedScrollEnabled>
      <Text selectable style={[styles.preText, { color: colors.text }]}>{text}</Text>
    </ScrollView>
  </View>;
}

// Authored fragments are separated by a space, except before punctuation.
function InlineParts({ parts, colors, copy, onOpenLink }) {
  return <Text style={[styles.body, { color: colors.textSecondary }]}>
    {parts.map((part, index) => {
      const [kind, text, url] = part;
      const next = parts[index + 1];
      const separator = next && !/^[.,;:)]/.test(String(next[1])) ? ' ' : '';
      if (kind === 'b') return <Text key={index} style={[styles.body, styles.bold, { color: colors.text }]}>{`${text}${separator}`}</Text>;
      if (kind === 'em') return <Text key={index} style={[styles.body, styles.emphasis]}>{`${text}${separator}`}</Text>;
      if (kind === 'code') return <Text key={index} style={[styles.code, { color: colors.text }]}>{`${text}${separator}`}</Text>;
      if (kind === 'a' || kind === 'clink') return <Text key={index} accessibilityRole="link"
        onPress={() => onOpenLink?.(kind === 'clink' ? copy[url] : url, text)}
        style={[styles.body, styles.link, { color: colors.accent }]}>{`${text}${separator}`}</Text>;
      return <Text key={index} style={[styles.body, { color: colors.textSecondary }]}>{`${text}${separator}`}</Text>;
    })}
  </Text>;
}

function Parts({ parts, copy, colors, labels, copyState, copyKey, onCopy, onOpenLink }) {
  const segments = [];
  let inline = [];
  function flush() {
    if (!inline.length) return;
    segments.push({ kind: 'text', parts: inline });
    inline = [];
  }
  parts.forEach((part, index) => {
    if (part[0] === 'copy') {
      flush();
      segments.push({ kind: 'copy', key: part[1], index });
    } else if (part[0] === 'pre') {
      flush();
      segments.push({ kind: 'pre', text: part[1], index });
    } else {
      inline.push(part);
    }
  });
  flush();
  return <View style={styles.partGroup}>
    {segments.map(segment => {
      if (segment.kind === 'copy') return <CopyValue key={`copy-${segment.index}`}
        value={copy[segment.key] || ''} label={segment.key} colors={colors}
        labels={labels} state={copyState[`${copyKey}:${segment.key}`]}
        onCopy={value => onCopy(value, `${copyKey}:${segment.key}`)} />;
      if (segment.kind === 'pre') return <PreBlock key={`pre-${segment.index}`} text={segment.text}
        colors={colors} labels={labels}
        state={copyState[`${copyKey}:pre-${segment.index}`]}
        onCopy={value => onCopy(value, `${copyKey}:pre-${segment.index}`)} />;
      return <InlineParts key={`text-${segment.index}`} parts={segment.parts} colors={colors}
        copy={copy} onOpenLink={onOpenLink} />;
    })}
  </View>;
}

function Steps({ steps = [], boxed = true, copy, colors, labels, copyState, copyKey, onCopy, onOpenLink }) {
  const shared = { copy, colors, labels, copyState, onCopy, onOpenLink };
  return <View role="list" style={styles.steps}>
    {steps.map((step, index) => {
      const parts = Array.isArray(step) ? step : step.parts || [];
      return <View key={index} role="listitem" style={styles.step}>
        <View style={[styles.number, { backgroundColor: colors.surface, borderColor: colors.border }]}>
          <Text style={[styles.numberText, { color: colors.text }]}>{index + 1}</Text>
        </View>
        <View style={styles.stepBody}>
          <Parts {...shared} parts={parts} copyKey={`${copyKey}:${index}`} />
          {step.items ? <View style={boxed ? [styles.items, { borderColor: colors.border }] : styles.itemsPlain}>{step.items.map((item, itemIndex) =>
            <View key={itemIndex} style={[boxed ? styles.itemRow : styles.itemPlain, itemIndex ? { borderTopWidth: 1, borderTopColor: colors.border } : null]}>
              <Parts {...shared} parts={item} copyKey={`${copyKey}:${index}:${itemIndex}`} />
            </View>)}</View> : null}
        </View>
      </View>;
    })}
  </View>;
}

/** Show or hide the steps without leaving the card. */
function Disclosure({ open, onToggle, label, colors }) {
  return <Pressable accessibilityRole="button" accessibilityState={{ expanded: open }}
    accessibilityLabel={label} onPress={onToggle} style={styles.summary}>
    <Text style={[styles.summaryMarker, { color: colors.accent }]}>{open ? '▼' : '▶'}</Text>
    <Text style={[styles.summaryText, { color: colors.accent }]}>{label}</Text>
  </Pressable>;
}

/**
 * Shared setup-guide presentation for any provider that is set up by pasting
 * values into another app. One card, in a fixed order: status, the value to
 * copy, its actions, then numbered steps and notes. A provider only supplies
 * data: `primary`, `actions`, `steps` or `methods`, and `notes`.
 *
 * Copy values, links, actions and their transport are supplied by the caller;
 * the browser adapter keeps token-bearing URLs in the server fallback and a
 * native adapter owns clipboard access.
 */
export function SetupGuide({
  guide,
  copy = {},
  onCopy,
  onOpenLink,
  onAction,
  labels,
  palette = {},
  grouped = false,
}) {
  // A guide that does not ask to be folded opens on its steps.
  const [open, setOpen] = useState(!guide.collapsed);
  const [method, setMethod] = useState(0);
  const [copyState, setCopyState] = useState({});
  const light = isLightTheme(palette, useColorScheme());
  const colors = { ...defaultPalette, ...palette, isLight: light };
  const text = { ...defaultLabels, ...labels };
  const badge = guide.badge ? badgePalette(colors, guide.badge.tone) : colors;
  // Code and value boxes sit one shade below the card they are drawn on.
  const inner = { ...colors, surface: colors.surfaceDim || colors.surface };

  async function copyValue(value, key) {
    if (!value) return;
    if (!onCopy) {
      setCopyState(current => ({ ...current, [key]: 'error' }));
      return;
    }
    setCopyState(current => ({ ...current, [key]: 'copying' }));
    try {
      await onCopy(value, key);
      setCopyState(current => ({ ...current, [key]: 'copied' }));
    } catch {
      setCopyState(current => ({ ...current, [key]: 'error' }));
    }
  }

  const methods = guide.methods || [];
  const chosen = methods[method];
  const steps = chosen ? chosen.steps : guide.steps;
  const collapsible = guide.collapsed && !guide.bare;
  const showSteps = !collapsible || open;

  if (grouped && !guide.bare) {
    const plain = value => [styles.body, { color: value || colors.textSecondary }];
    const instructions = <View style={styles.instructions}>
      {methods.length ? <SelectField id="setup-method" name="setup-method" label={guide.methodLabel || text.method}
        value={String(method)} palette={colors}
        options={methods.map((item, index) => ({ value: String(index), label: item.title }))}
        onChange={event => setMethod(Number(event.target.value))} /> : null}
      {chosen?.description ? <Text style={[styles.small, { color: colors.textMuted }]}>{chosen.description}</Text> : null}
      <Steps key={method} boxed={false} steps={steps || []} copy={copy} colors={inner} labels={text} copyState={copyState}
        copyKey={`steps-${method}`} onCopy={copyValue} onOpenLink={onOpenLink} />
      {(guide.notes || []).map(note => <Text key={note} style={[styles.small, { color: colors.textMuted }]}>{note}</Text>)}
    </View>;
    // The value to copy and its actions are rows; the steps open beneath their own row.
    return <RowGroup title={guide.title} intro={guide.description || null} palette={colors}
      accessory={guide.badge?.label ? <Chip label={guide.badge.label} palette={badge} /> : null}>
      {guide.warning ? <GroupBody key="warning"><View accessibilityRole="alert">
        <Text style={[plain(toneText(colors, 'warning')), styles.bold]}>{guide.warning.title}</Text>
        <Text style={plain()}>{guide.warning.text}</Text>
      </View></GroupBody> : null}
      {guide.badge?.summary ? <GroupedRow key="status" label={guide.badge.summary} palette={colors}
        after={guide.badge.tooltip ? <Tooltip label={guide.badge.label} text={guide.badge.tooltip} palette={colors} /> : null} /> : null}
      {guide.primary ? <GroupBody key="value"><CopyValue boxed={false} name={guide.primary.label} value={copy[guide.primary.key] || ''}
        label={guide.primary.label} colors={colors} labels={text}
        state={copyState[`primary:${guide.primary.key}`]}
        onCopy={value => copyValue(value, `primary:${guide.primary.key}`)} /></GroupBody> : null}
      {onAction ? (guide.actions || []).map(action => <GroupedRow key={action.key} label={action.hint || action.label} palette={colors}
        accessory={<Button label={action.label} tone="surface" size="sm" width="auto" onPress={() => onAction(action.key)} />} />) : null}
      <DisclosureRow key="steps" label={open ? text.hideSteps : text.showSteps} open={open} palette={colors}
        onPress={() => setOpen(current => !current)}>{instructions}</DisclosureRow>
    </RowGroup>;
  }

  const body = <View style={styles.content}>
    {!guide.bare && guide.description ? <Text style={[styles.body, { color: colors.textSecondary }]}>{guide.description}</Text> : null}
    {guide.warning ? <View accessibilityRole="alert" style={[styles.callout, { borderColor: colors.warning }]}>
      <Text style={[styles.body, styles.bold, { color: colors.text }]}>{guide.warning.title}</Text>
      <Text style={[styles.body, { color: colors.textSecondary }]}>{guide.warning.text}</Text>
    </View> : null}
    {guide.badge?.summary ? <View style={styles.statusRow}>
      {guide.badge.tooltip ? <Tooltip label={guide.badge.label} text={guide.badge.tooltip} textSize={12} palette={colors} /> : null}
      <Text style={[styles.small, { color: colors.textMuted }]}>{guide.badge.summary}</Text>
    </View> : null}
    {guide.primary ? <CopyValue name={guide.primary.label} value={copy[guide.primary.key] || ''}
      label={guide.primary.label} colors={inner} labels={text}
      state={copyState[`primary:${guide.primary.key}`]}
      onCopy={value => copyValue(value, `primary:${guide.primary.key}`)} /> : null}
    {guide.actions?.length && onAction ? <View style={styles.actions}>
      {guide.actions.map(action => <View key={action.key} style={styles.action}>
        <Button label={action.label} tone="surface" size="sm" width="auto"
          onPress={() => onAction(action.key)} />
        {action.hint ? <Text style={[styles.small, { color: colors.textMuted }]}>{action.hint}</Text> : null}
      </View>)}
    </View> : null}
    <View style={[styles.section, !guide.bare && { borderTopWidth: 1, borderTopColor: colors.border }]}>
      {collapsible ? <Disclosure open={open} onToggle={() => setOpen(current => !current)}
        label={open ? text.hideSteps : text.showSteps} colors={colors} />
        : guide.heading ? <Text role="heading" aria-level={4} style={[styles.heading, { color: colors.text }]}>{guide.heading}</Text> : null}
      {showSteps && methods.length ? <View style={styles.field}>
        <SelectField id="setup-method" name="setup-method" label={guide.methodLabel || text.method}
          value={String(method)} palette={colors}
          options={methods.map((item, index) => ({ value: String(index), label: item.title }))}
          onChange={event => setMethod(Number(event.target.value))} />
        {chosen?.description ? <Text style={[styles.small, { color: colors.textMuted }]}>{chosen.description}</Text> : null}
      </View> : null}
      {showSteps ? <Steps key={method} steps={steps || []} copy={copy} colors={inner} labels={text} copyState={copyState} copyKey={`steps-${method}`}
        onCopy={copyValue} onOpenLink={onOpenLink} /> : null}
      {showSteps && guide.notes?.length ? <View style={[styles.callout, { borderColor: colors.border }]}>
        {guide.notes.map(note => <Text key={note} style={[styles.small, { color: colors.textMuted }]}>{note}</Text>)}
      </View> : null}
    </View>
  </View>;

  if (guide.bare) return body;
  return <SettingsCard title={guide.title} badge={guide.badge?.label} palette={badge}>{body}</SettingsCard>;
}

const styles = StyleSheet.create({
  content: { gap: 14, minWidth: 0 },
  body: { fontSize: 13, lineHeight: 20 },
  small: { fontSize: 12, lineHeight: 17, flexShrink: 1 },
  bold: { fontWeight: '700' },
  emphasis: { fontStyle: 'italic' },
  code: { fontFamily: 'Courier', fontSize: 12, lineHeight: 18 },
  codeBlock: { flexGrow: 1, flexShrink: 1, flexBasis: 200, minWidth: 0, wordBreak: 'break-all', overflowWrap: 'anywhere' },
  link: { textDecorationLine: 'underline' },
  rowTitle: { fontSize: 16, lineHeight: 22 },
  label: { fontSize: 11, fontWeight: '600', letterSpacing: 0.6, textTransform: 'uppercase' },
  field: { gap: 6, minWidth: 0 },
  copyPlain: { flexDirection: 'row', alignItems: 'center', gap: 12, minWidth: 0 },
  copyRow: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 8, minWidth: 0, borderWidth: 1, borderRadius: 8, paddingLeft: 12, paddingRight: 8, paddingVertical: 8 },
  preBlock: { alignSelf: 'stretch', borderWidth: 1, borderRadius: 8, minWidth: 0, overflow: 'hidden' },
  preHeader: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8, borderBottomWidth: 1, paddingLeft: 12, paddingRight: 8, paddingVertical: 6 },
  pre: { maxHeight: 288, minWidth: 0 },
  preText: { padding: 12, fontFamily: 'Courier', fontSize: 12, lineHeight: 18 },
  statusRow: { flexDirection: 'row', alignItems: 'center', gap: 4, minWidth: 0 },
  actions: { gap: 8 },
  action: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 8 },
  instructions: { gap: 14, minWidth: 0, paddingBottom: 14 },
  section: { gap: 14, paddingTop: 12, minWidth: 0 },
  callout: { gap: 6, borderWidth: 1, borderRadius: 8, paddingHorizontal: 12, paddingVertical: 10 },
  heading: { fontSize: 15, fontWeight: '600', lineHeight: 22 },
  steps: { gap: 14, minWidth: 0 },
  step: { flexDirection: 'row', alignItems: 'flex-start', gap: 10, minWidth: 0 },
  number: { width: 22, height: 22, borderRadius: 11, borderWidth: 1, alignItems: 'center', justifyContent: 'center' },
  numberText: { fontSize: 11, fontWeight: '700' },
  stepBody: { flex: 1, gap: 8, minWidth: 0 },
  partGroup: { gap: 8, flexShrink: 1, minWidth: 0 },
  items: { borderWidth: 1, borderRadius: 8, minWidth: 0 },
  itemsPlain: { minWidth: 0 },
  itemPlain: { paddingVertical: 8, minWidth: 0 },
  itemRow: { paddingHorizontal: 12, paddingVertical: 8, minWidth: 0 },
  summary: { flexDirection: 'row', alignItems: 'center', gap: 6, alignSelf: 'flex-start', paddingVertical: 2 },
  summaryMarker: { fontSize: 11 },
  summaryText: { fontSize: 14, fontWeight: '500' },
});
