import React from 'react';
import { StyleSheet, View } from 'react-native';
import { actionIcons } from './actionIcons';
import { Button } from './Button';
import { RowGroup, GroupedRow, GroupHeading, GroupedSelectRow, GroupedTextRow, GroupedListRow, GroupNote, Explanation } from './GroupedRows';
import { DateTimePicker } from './DateTimePicker';
import { RelatedMediaRow } from './DetailSecondary';
import { uiText } from './uiText';

// One section of the Tracking window's Metadata tab, built from the same grouped-card rows as
// the Collection tab and the Media Details sidebar. Props only: the platform adapter owns the
// values, the saving and whatever fills the search results.
export function MetadataSection({
  model, values = {}, onChange, onSubmit, busy = false, query = '', onQuery, onSearchFocus,
  results, linkProps, palette, variant, onRemoveAssociation, onPersonalAction,
  locked, onToggleLock,
}) {
  const muted = { color: palette.textMuted };

  function row(spec) {
    const icon = spec.icon ? actionIcons[spec.icon] : undefined;
    const change = value => onChange?.(spec.name, value);
    const key = spec.name || spec.href || spec.label;
    const lock = model.lockInput && locked
      ? { label: spec.label, locked: locked.has(spec.name), onPress: () => onToggleLock?.(spec.name) }
      : undefined;
    let control;
    if (spec.type === 'link') {
      return <GroupedRow key={key} icon={icon} label={spec.label} chevron palette={palette}
        linkProps={linkProps?.(spec.href)} />;
    }
    if (spec.type === 'association') {
      control = <GroupedRow icon={icon} label={spec.label} value={spec.value} palette={palette} wrap
        accessory={<Button label={spec.removeLabel || uiText('Remove')} tone="surface"
          disabled={busy} onPress={() => onRemoveAssociation?.(spec)} />} />;
    } else if (spec.type === 'value') {
      control = <GroupedRow icon={icon} label={spec.label} value={spec.value} palette={palette} />;
    } else if (spec.type === 'select') {
      control = <GroupedSelectRow icon={icon} label={spec.label} value={values[spec.name] ?? ''}
        options={spec.options} onChange={({ target }) => change(target.value)} filter popover palette={palette} />;
    } else if (spec.type === 'date') {
      control = <GroupedRow icon={icon} label={spec.label} lock={lock} wrap palette={palette}>
        <DateTimePicker compact value={values[spec.name] ?? ''} onChange={change} palette={palette} />
      </GroupedRow>;
    } else if (spec.type === 'list') {
      // Its own lines replace the "one per line" help.
      return <GroupedListRow key={key} icon={icon} lock={lock} label={spec.label}
        value={values[spec.name] ?? ''} onChangeText={change} palette={palette} />;
    } else {
      control = <GroupedTextRow icon={icon} label={spec.label} required={spec.required}
        multiline={spec.type === 'multiline'} value={values[spec.name] ?? ''} placeholder={spec.placeholder}
        keyboardType={spec.type === 'number' ? 'decimal-pad' : undefined} onChangeText={change} lock={lock}
        palette={palette} />;
    }
    if (!spec.help) return React.cloneElement(control, { key });
    return <View key={key}>
      {control}
      <Explanation style={[styles.rowHelp, muted]} moreColor={palette.accent}>{spec.help}</Explanation>
    </View>;
  }

  return <View style={styles.section}>
    <View style={styles.intro}>
      <GroupHeading title={model.title} palette={palette} variant={variant} />
      {model.help ? <GroupNote palette={palette}>{model.help}</GroupNote> : null}
      {(model.paragraphs || []).map(text => <GroupNote key={text} palette={palette}>{text}</GroupNote>)}
    </View>
    {model.rows?.length ? <RowGroup palette={palette} variant={variant}>
      {model.rows.map(row)}
    </RowGroup> : null}
    {model.relatedMedia && onPersonalAction ? <RowGroup palette={palette} variant={variant}>
      <RelatedMediaRow initial={model.relatedMedia} palette={palette} onAction={onPersonalAction} />
    </RowGroup> : null}
    {model.note ? <GroupNote palette={palette}>{model.note}</GroupNote> : null}
    {model.submit ? <View style={styles.actions}>
      <Button label={model.submit.label} busy={busy} disabled={busy} onPress={onSubmit} />
    </View> : null}
    {model.search ? <>
      {model.search.help ? <GroupNote palette={palette}>{model.search.help}</GroupNote> : null}
      <RowGroup palette={palette} variant={variant}>
        <GroupedTextRow label={model.search.label || uiText('Search')} value={query} onChangeText={onQuery}
          onFocus={onSearchFocus} placeholder={model.search.placeholder} palette={palette} />
      </RowGroup>
      {results}
    </> : null}
  </View>;
}

const styles = StyleSheet.create({
  section: { gap: 10, width: '100%' },
  intro: { gap: 4 },
  rowHelp: { fontSize: 13, lineHeight: 18, paddingBottom: 10, marginTop: -6 },
  actions: { flexDirection: 'row', justifyContent: 'flex-end' },
});
