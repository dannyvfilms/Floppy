import React from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { CollectionBreakdownRow, CollectionGroup, CollectionRow, CollectionSectionHeading } from './CollectionCopies';
import { RatingSheet } from './RatingSheet';

// One List Information panel for web and native: everything about a list
// that used to hide behind hover — description, counts, completion,
// media type mix, visibility, people and the smart rule summary — in a
// single touch- and keyboard-friendly sheet. Presentation only: callers
// pass the data they already loaded (no extra requests) and sections
// with nothing to show are omitted. The Django pages render the same
// sections from their server context in
// lists/components/list_information.html.

const identity = message => message;

export function ListInformationPanel({
  description = '',
  itemsCount = 0,
  completedCount = null,
  completionPercent = null,
  mediaTypes = [],
  visibilityLabel = '',
  owner = '',
  collaborators = [],
  viewersCount = 0,
  smartSummary = null,
  palette,
  translate = identity,
  variant = 'native',
}) {
  const completion = completionPercent != null
    ? { percent: Math.max(0, Math.min(100, completionPercent)), count: completedCount }
    : null;
  const people = [
    owner ? { label: translate('Owner'), value: owner } : null,
    collaborators.length > 1 || (collaborators.length === 1 && owner && collaborators[0] !== owner)
      ? { label: translate('Collaborators'), value: collaborators.join(', ') }
      : null,
    viewersCount > 0
      ? { label: translate('Viewers'), value: `${viewersCount} · ${translate('view only')}` }
      : null,
  ].filter(Boolean);

  return <View style={styles.panel}>
    {description ? <View>
      <CollectionSectionHeading title={translate('About')} palette={palette} variant={variant} />
      <Text style={[styles.description, { color: palette.textSecondary }]}>{description}</Text>
    </View> : null}

    <CollectionGroup title={translate('Items')} palette={palette} variant={variant}>
      <CollectionRow label={translate('Total items')} value={String(itemsCount)} palette={palette} />
      {completion ? <CollectionRow label={translate('Completed')}
        value={`${completion.count != null ? `${completion.count} of ${itemsCount} · ` : ''}${completion.percent}%`}
        palette={palette} /> : null}
    </CollectionGroup>
    {completion ? <View style={[styles.progressTrack, { backgroundColor: palette.surfaceStrong }]}
      accessibilityRole="progressbar" accessibilityValue={{ min: 0, max: 100, now: completion.percent }}
      accessibilityLabel={translate('Completion')}>
      <View style={[styles.progressFill, { width: `${completion.percent}%`, backgroundColor: palette.accent }]} />
    </View> : null}

    {mediaTypes.length ? <View>
      <CollectionSectionHeading title={translate('Media Types')} palette={palette} variant={variant} />
      <View style={styles.breakdownBar}>
        {mediaTypes.map(entry => <View key={entry.value}
          style={{ flexBasis: `${entry.percent}%`, flexGrow: 0, flexShrink: 0, backgroundColor: entry.color || palette.accent }} />)}
      </View>
      <View style={[styles.breakdownCard, { backgroundColor: palette.surface, borderColor: palette.border }]}>
        {mediaTypes.map(entry => <CollectionBreakdownRow key={entry.value} label={entry.label}
          value={`${entry.count} · ${entry.percent}%`} swatch={entry.color || palette.accent} palette={palette} />)}
      </View>
    </View> : null}

    {visibilityLabel ? <CollectionGroup title={translate('Visibility')} palette={palette} variant={variant}>
      <CollectionRow label={translate('Visibility')} value={visibilityLabel} palette={palette} />
    </CollectionGroup> : null}

    {people.length ? <CollectionGroup title={translate('Shared with')} palette={palette} variant={variant}>
      {people.map(person => <CollectionRow key={person.label} label={person.label}
        value={person.value} palette={palette} />)}
    </CollectionGroup> : null}

    {smartSummary ? <View>
      <CollectionSectionHeading title={translate('Smart Rules')} palette={palette} variant={variant} />
      {smartSummary}
    </View> : null}
  </View>;
}

export function ListInformationModal({ open, onClose, palette, renderSheet, translate = identity, variant = 'native', ...panelProps }) {
  const title = translate('List Information');
  const body = <ListInformationPanel palette={palette} translate={translate} variant={variant} {...panelProps} />;
  return renderSheet ? renderSheet({ open, title, onClose, children: body })
    : <RatingSheet open={open} title={title} onClose={onClose} palette={palette} fitContent
        closeLabel={translate('Close')}>{body}</RatingSheet>;
}

const styles = StyleSheet.create({
  panel: { gap: 16 },
  description: { fontSize: 14, lineHeight: 20, paddingHorizontal: 12 },
  progressTrack: { height: 10, borderRadius: 5, overflow: 'hidden', marginTop: -8 },
  progressFill: { height: '100%' },
  breakdownBar: { flexDirection: 'row', height: 12, borderRadius: 6, overflow: 'hidden', marginBottom: 8 },
  breakdownCard: { borderWidth: 1, borderRadius: 10, paddingVertical: 6, paddingHorizontal: 12, gap: 4 },
});
