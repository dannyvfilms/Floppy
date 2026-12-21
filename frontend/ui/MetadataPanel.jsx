import React from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { actionIcons } from './actionIcons';
import { Button } from './Button';
import { RowGroup, GroupedRow, GroupHeading, GroupedSelectRow, GroupedTextRow } from './GroupedRows';
import { DateTimePicker } from './DateTimePicker';
import { RelatedMediaRow } from './DetailSecondary';
import { uiText } from './uiText';

// One section of the Tracking window's Metadata tab, built from the same grouped-card rows as
// the Collection tab and the Media Details sidebar. Props only: the platform adapter owns the
// values, the saving and whatever fills the search results.
export function MetadataSection({
  model, values = {}, onChange, onSubmit, busy = false, query = '', onQuery, onSearchFocus,
  results, linkProps, palette, variant, onRemoveAssociation, onPersonalAction,
}) {
  const muted = { color: palette.textMuted };

  function row(spec) {
    const icon = spec.icon ? actionIcons[spec.icon] : undefined;
    const change = value => onChange?.(spec.name, value);
    const key = spec.name || spec.href || spec.label;
    let control;
    if (spec.type === 'link') {
      return <GroupedRow key={key} icon={icon} label={spec.label} chevron palette={palette}
        linkProps={linkProps?.(spec.href)} />;
    }
    if (spec.type === 'association') {
      control = <GroupedRow icon={icon} label={spec.label} value={spec.value} palette={palette} wrap
        accessory={<Button label={spec.removeLabel || uiText('Remove')} tone="surface" palette={palette}
          disabled={busy} onPress={() => onRemoveAssociation?.(spec)} />} />;
    } else if (spec.type === 'value') {
      control = <GroupedRow icon={icon} label={spec.label} value={spec.value} palette={palette} />;
    } else if (spec.type === 'select') {
      control = <GroupedSelectRow icon={icon} label={spec.label} value={values[spec.name] ?? ''}
        options={spec.options} onChange={({ target }) => change(target.value)} filter popover palette={palette} />;
    } else if (spec.type === 'date') {
      control = <GroupedRow icon={icon} label={spec.label} palette={palette}>
        <DateTimePicker value={values[spec.name] ?? ''} onChange={change} palette={palette} />
      </GroupedRow>;
    } else {
      control = <GroupedTextRow icon={icon} label={spec.label} required={spec.required}
        multiline={spec.type === 'multiline'} value={values[spec.name] ?? ''} placeholder={spec.placeholder}
        keyboardType={spec.type === 'number' ? 'decimal-pad' : undefined} onChangeText={change}
        palette={palette} />;
    }
    if (!spec.help) return React.cloneElement(control, { key });
    return <View key={key}>
      {control}
      <Text style={[styles.rowHelp, muted]}>{spec.help}</Text>
    </View>;
  }

  return <View style={styles.section}>
    <View style={styles.intro}>
      <GroupHeading title={model.title} palette={palette} variant={variant} />
      {model.help ? <Text style={[styles.help, muted]}>{model.help}</Text> : null}
      {(model.paragraphs || []).map(text => <Text key={text}
        style={[styles.help, { color: palette.textSecondary }]}>{text}</Text>)}
    </View>
    {model.rows?.length ? <RowGroup palette={palette} variant={variant}>
      {model.rows.map(row)}
    </RowGroup> : null}
    {model.relatedMedia && onPersonalAction ? <RowGroup palette={palette} variant={variant}>
      <RelatedMediaRow initial={model.relatedMedia} palette={palette} onAction={onPersonalAction} />
    </RowGroup> : null}
    {model.note ? <Text style={[styles.help, muted]}>{model.note}</Text> : null}
    {model.submit ? <View style={styles.actions}>
      <Button label={model.submit.label} busy={busy} disabled={busy} palette={palette} onPress={onSubmit} />
    </View> : null}
    {model.search ? <>
      {model.search.help ? <Text style={[styles.help, muted]}>{model.search.help}</Text> : null}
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
  help: { fontSize: 13, lineHeight: 19 },
  rowHelp: { fontSize: 13, lineHeight: 18, paddingBottom: 10, marginTop: -6 },
  actions: { flexDirection: 'row', justifyContent: 'flex-end' },
});
