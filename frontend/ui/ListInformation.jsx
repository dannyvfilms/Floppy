import React from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { CollectionBreakdownRow, CollectionGroup, CollectionRow, CollectionSectionHeading, CollectionSummaryCard } from './CollectionCopies';
import { RatingSheet } from './RatingSheet';

// One List Information panel for web and native: everything about a list
// that used to hide behind hover — description, counts, completion,
// media type mix, visibility, people and the smart rule summary — in a
// single touch- and keyboard-friendly sheet. Presentation only: callers
// pass the data they already loaded (no extra requests) and sections
// with nothing to show are omitted. The two bars use the Collection
// Summary's expandable stacked-bar card (`CollectionSummaryCard`); the
// Django pages render the same card shapes from their server context in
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
  const itemWord = itemsCount === 1 ? translate('item') : translate('items');
  const completion = completionPercent != null
    ? { percent: Math.max(0, Math.min(100, completionPercent)), count: completedCount }
    : null;
  const remaining = completion && completion.count != null ? Math.max(0, itemsCount - completion.count) : null;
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

    {completion ? <View>
      <CollectionSectionHeading title={translate('Items')} palette={palette} variant={variant} />
      <CollectionSummaryCard
        title={`${itemsCount} ${itemWord}`}
        meta={`${completion.percent}%`}
        caption={completion.count != null ? `${completion.count} of ${itemsCount} ${translate('completed')}` : null}
        segments={[{
          key: 'completed', value: completion.count ?? completion.percent, color: palette.accent,
        }]}
        fill={completion.percent}
        label={translate('completion breakdown')}
        palette={palette} variant={variant}>
        <CollectionBreakdownRow label={translate('Completed')} value={String(completion.count ?? 0)}
          swatch={palette.accent} palette={palette} />
        {remaining != null ? <CollectionBreakdownRow label={translate('Remaining')} value={String(remaining)}
          swatch={palette.surfaceStrong} palette={palette} /> : null}
      </CollectionSummaryCard>
    </View> : <CollectionGroup title={translate('Items')} palette={palette} variant={variant}>
      <CollectionRow label={translate('Total items')} value={String(itemsCount)} palette={palette} />
    </CollectionGroup>}

    {mediaTypes.length ? <View>
      <CollectionSectionHeading title={translate('Media Types')} palette={palette} variant={variant} />
      <CollectionSummaryCard
        title={`${mediaTypes.length} ${mediaTypes.length === 1 ? translate('media type') : translate('media types')}`}
        meta={`${itemsCount} ${itemWord}`}
        segments={mediaTypes.map(entry => ({
          key: entry.value, value: entry.count, color: entry.color || palette.accent,
        }))}
        label={translate('media type breakdown')}
        defaultExpanded
        palette={palette} variant={variant}>
        {mediaTypes.map(entry => <CollectionBreakdownRow key={entry.value} label={entry.label}
          value={`${entry.count} · ${entry.percent}%`} swatch={entry.color || palette.accent} palette={palette} />)}
      </CollectionSummaryCard>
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
});
