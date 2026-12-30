import { uiLabels } from './uiText';
// Who can read a note (#2449). One grouped section for every place a note is
// written: the tracking form (web and Expo), the Expo quick notes dialog and the
// review page's owner controls.
import React from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { GroupedRow, GroupedSelectRow, GroupedSwitchRow, RowGroup } from './GroupedRows';

const VISIBILITIES = ['private', 'unlisted', 'public'];
const DEFAULT_LABELS = uiLabels({
  title: 'Sharing',
  visibility: 'Visibility',
  private: 'Private',
  unlisted: 'Unlisted',
  public: 'Public',
  spoilers: 'Spoilers',
  share: 'Share link',
  privateHelp: 'Only you can read this note.',
  unlistedHelp: 'Anyone with the link can read it.',
  publicHelp: 'Anyone with the link can read it. It also appears on your profile.',
  emptyHelp: 'Write a note to share it.',
});

export function reviewLabels(labels) {
  return { ...DEFAULT_LABELS, ...labels };
}

export function ReviewShareFields({
  visibility = 'private',
  spoilers = false,
  hasText = true,
  onVisibilityChange,
  onSpoilersChange,
  onShare,
  disabled = false,
  labels,
  palette,
  renderPicker,
}) {
  const copy = reviewLabels(labels);
  // Publishing needs text; an empty note always reads as private.
  const current = hasText && VISIBILITIES.includes(visibility) ? visibility : 'private';
  const shared = current !== 'private';
  return <View>
    <RowGroup title={copy.title} palette={palette}>
      <GroupedSelectRow key="visibility" label={copy.visibility} palette={palette} popover
        renderPicker={renderPicker} disabled={disabled || !hasText} value={current}
        options={VISIBILITIES.map(value => ({ value, label: copy[value] }))}
        onChange={event => onVisibilityChange?.(event.target.value)} />
      {shared ? <GroupedSwitchRow key="spoilers" label={copy.spoilers} palette={palette}
        disabled={disabled} value={Boolean(spoilers)} onValueChange={onSpoilersChange} /> : null}
      {shared && onShare ? <GroupedRow key="share" label={copy.share} tone="accent" palette={palette}
        onPress={disabled ? undefined : onShare} /> : null}
    </RowGroup>
    <Text accessibilityLiveRegion="polite" style={[styles.help, { color: palette?.textMuted }]}>
      {hasText ? copy[`${current}Help`] : copy.emptyHelp}
    </Text>
  </View>;
}

const styles = StyleSheet.create({
  help: { fontSize: 13, lineHeight: 18, paddingHorizontal: 16, paddingTop: 6, paddingBottom: 4 },
});
