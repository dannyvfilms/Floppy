import React from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { actionIcons } from './actionIcons';
import { Button } from './Button';
import {
  CollectionGroup, CollectionRow, CollectionSectionHeading, CollectionSelectRow, CollectionTextRow,
} from './CollectionCopies';
import { DateTimePicker } from './DateTimePicker';

// One section of the Tracking window's Metadata tab, built from the same grouped-card rows as
// the Collection tab and the Media Details sidebar. Props only: the platform adapter owns the
// values, the saving and whatever fills the search results.
export function MetadataSection({
  model, values = {}, onChange, onSubmit, busy = false, query = '', onQuery, onSearchFocus,
  results, linkProps, palette, variant = 'native', onRemoveAssociation,
}) {
  const muted = { color: palette.textMuted };

  function row(spec) {
    const icon = spec.icon ? actionIcons[spec.icon] : undefined;
    const change = value => onChange?.(spec.name, value);
    const key = spec.name || spec.href || spec.label;
    let control;
    if (spec.type === 'link') {
      return <CollectionRow key={key} icon={icon} label={spec.label} chevron palette={palette}
        linkProps={linkProps?.(spec.href)} />;
    }
    if (spec.type === 'association') {
      control = <CollectionRow icon={icon} label={spec.label} value={spec.value} palette={palette}>
        <Text accessibilityRole="button" onPress={() => onRemoveAssociation?.(spec)}
          style={[styles.remove, { color: palette.link || palette.accent }]}>
          {spec.removeLabel || 'Remove'}
        </Text>
      </CollectionRow>;
    } else if (spec.type === 'value') {
      control = <CollectionRow icon={icon} label={spec.label} value={spec.value} palette={palette} />;
    } else if (spec.type === 'select') {
      control = <CollectionSelectRow icon={icon} label={spec.label} value={values[spec.name] ?? ''}
        options={spec.options} onChange={({ target }) => change(target.value)} filter popover palette={palette} />;
    } else if (spec.type === 'date') {
      control = <CollectionRow icon={icon} label={spec.label} palette={palette}>
        <DateTimePicker value={values[spec.name] ?? ''} onChange={change} palette={palette} />
      </CollectionRow>;
    } else {
      control = <CollectionTextRow icon={icon} label={spec.label} required={spec.required}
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
      <CollectionSectionHeading title={model.title} palette={palette} variant={variant} />
      {model.help ? <Text style={[styles.help, muted]}>{model.help}</Text> : null}
      {(model.paragraphs || []).map(text => <Text key={text}
        style={[styles.help, { color: palette.textSecondary }]}>{text}</Text>)}
    </View>
    {model.rows?.length ? <CollectionGroup palette={palette} variant={variant}>
      {model.rows.map(row)}
    </CollectionGroup> : null}
    {model.note ? <Text style={[styles.help, muted]}>{model.note}</Text> : null}
    {model.submit ? <View style={styles.actions}>
      <Button label={model.submit.label} busy={busy} disabled={busy} palette={palette} onPress={onSubmit} />
    </View> : null}
    {model.search ? <>
      {model.search.help ? <Text style={[styles.help, muted]}>{model.search.help}</Text> : null}
      <CollectionGroup palette={palette} variant={variant}>
        <CollectionTextRow label={model.search.label || 'Search'} value={query} onChangeText={onQuery}
          onFocus={onSearchFocus} placeholder={model.search.placeholder} palette={palette} />
      </CollectionGroup>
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
  remove: { fontSize: 14, fontWeight: '600', marginLeft: 12 },
});
