import { uiLabels } from '../ui/uiText';
import React, { useEffect, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { Button } from '../ui/Button';
import { FilePicker } from '../ui/controls/FilePicker';
import { Form, useForm } from '../ui/controls/Form';
import { Chip } from '../settings/Chip';
import { GroupNote, GroupedRow, GroupedSelectRow, GroupedTextRow, RowGroup } from '../ui/GroupedRows';
import { themePalette } from '../ui/themePalette';
import { MediaTypesRow } from './MediaTypesRow';

const defaultPalette = themePalette([
  'background', 'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'text', 'textSecondary', 'textMuted',
  'link', 'accent', 'accentStrong', 'danger', 'success', 'warning',
], {
  radius: 6,
});

const defaultLabels = uiLabels({
  submit: 'Import',
  select: 'Select File',
  choose: 'Choose',
  blocked: 'This import mode is not supported by this provider.',
});

const BLOCKED_MODES = ['update_collection', 'watchlist'];

function chipPalette(colors) {
  return {
    ...colors,
    badgeBorder: colors.border,
    badgeBackground: colors.surfaceStrong,
    badgeText: colors.textSecondary,
    badgeHover: colors.surfaceMuted,
    interactiveStyle: {},
    focusStyle: {},
  };
}

/**
 * The legacy page reads the live import preferences from its Alpine host. The
 * universal component receives them as a prop and keeps the same local fallback
 * and allowed-mode normalization, so the blocked state follows the card above it.
 */
function normalizedPreferences(values, model) {
  const next = { ...(values || {}) };
  if (model.allowedModes) {
    next.mode = model.allowedModes.includes(next.mode) ? next.mode : model.defaultMode;
  }
  return next;
}

function initialValues(model, preferences) {
  const values = {};
  // Values the page fixes for this upload, such as which connection the file belongs to.
  Object.entries(model.hidden || {}).forEach(([name, value]) => {
    values[name] = value ?? '';
  });
  if (model.frequency) values.frequency = model.frequency;
  (model.postFields || []).forEach(field => {
    values[field.name] = preferences[field.key] ?? '';
  });
  if (model.mediaTypes?.length && model.mediaField) values[model.mediaField] = '';
  (model.selectFields || []).forEach(field => {
    values[field.name] = field.value ?? '';
  });
  if (model.mediaChoice) values[model.mediaChoice.name] = model.mediaChoice.value;
  (model.textFields || []).forEach(field => {
    values[field.name] = field.value ?? '';
  });
  return values;
}

function selectedFiles(files) {
  if (!files) return [];
  if (Array.isArray(files)) return files;
  if (typeof files.length === 'number') return Array.from(files);
  if (typeof files[Symbol.iterator] === 'function') return [...files];
  return [];
}

function fileNames(files) {
  return files.map(file => (typeof file === 'string' ? file : file?.name)).filter(Boolean).join(', ');
}

function FileImportBody({
  title,
  leading,
  model,
  preferences,
  copy,
  colors,
  chips,
  pickFiles,
  onOpenUrl,
  onOpenHref,
  onPickError,
  onSubmitError,
}) {
  const form = useForm();
  const [chosen, setChosen] = useState({});
  const files = model.files || [{
    field: model.fileField,
    accept: model.accept,
    selectLabel: model.selectLabel,
    multiple: model.multiple,
  }];
  const auto = model.autoSubmit !== false;
  const blocked = !model.anyMode && !model.allowedModes && BLOCKED_MODES.includes(preferences.mode);

  useEffect(() => {
    (model.postFields || []).forEach(field => {
      form.setValue(field.name, preferences[field.key] ?? '');
    });
  }, [form.setValue, model.postFields, preferences]);

  function submit() {
    Promise.resolve(form.submit()).catch(error => onSubmitError?.(error));
  }

  function chooseFile(file, event) {
    const picked = selectedFiles(event?.target?.files);
    if (!picked.length) return;
    setChosen(current => ({ ...current, [file.field]: fileNames(picked) }));
    form.setValue(file.field, picked);
    if (auto) submit();
  }

  const oneTime = model.oneTime && preferences.frequency !== 'once'
    ? <Chip label={model.oneTime.label} pill palette={chips} accessibilityHint={model.oneTime.title} /> : null;
  const linkRow = (label, url, linkProps) => (label && url ? <GroupedRow key={url} label={label} tone="accent" chevron palette={colors}
    linkProps={linkProps || {}} onPress={onOpenUrl ? event => { event?.preventDefault?.(); onOpenUrl(url); } : undefined} /> : null);

  // A source that needs something first, such as a connection, only links to it.
  if (model.href) {
    return <View style={styles.stack}>
      <RowGroup title={title} intro={model.description || null} palette={colors}>{leading}</RowGroup>
      <Button label={model.submitLabel} width="full" size="base" onPress={() => (onOpenHref || onOpenUrl)?.(model.href, model)} />
    </View>;
  }

  const uploads = files.filter(file => file.field);
  // Several files are rows that each choose their own; a single file is the card's one button.
  const several = uploads.length > 1;
  const picker = file => <FilePicker
    label={several ? copy.choose : file.selectLabel || model.selectLabel || copy.select}
    size={several ? 'sm' : 'base'}
    width={several ? 'auto' : 'full'}
    tone={auto ? 'primary' : 'surface'}
    accept={file.accept}
    multiple={file.multiple}
    disabled={blocked}
    pickFiles={pickFiles}
    onError={onPickError}
    onChange={event => chooseFile(file, event)} />;
  const description = [model.intro, model.sourceLabel ? `${model.sourceLabel}.` : '', model.description].filter(Boolean).join(' ');

  return <View style={styles.stack}>
    <RowGroup title={title} intro={description || null} note={model.note || null} accessory={oneTime} palette={colors}>
      {leading}
      {model.mediaTypes?.length ? <GroupedSelectRow key="media"
        id="file-import-media-type"
        name={model.mediaField}
        label={model.fieldLabel}
        value={form.values[model.mediaField] ?? ''}
        options={model.mediaTypes}
        palette={colors}
        onChange={event => form.setValue(model.mediaField, event.target.value)} /> : null}
      {(model.selectFields || []).map(field => <GroupedSelectRow
        key={field.name}
        id={`${model.id || 'file-import'}-${field.name}`}
        name={field.name}
        label={field.label}
        value={form.values[field.name] ?? ''}
        options={field.options}
        palette={colors}
        onChange={event => form.setValue(field.name, event.target.value)} />)}
      {model.mediaChoice ? <MediaTypesRow key="media-types" field={model.mediaChoice} id={`${model.id || 'file-import'}-media-types`}
        value={form.values[model.mediaChoice.name]} palette={colors}
        onChange={next => form.setValue(model.mediaChoice.name, next)} /> : null}
      {(model.textFields || []).map(field => <GroupedTextRow
        key={field.name}
        id={`file-import-${field.name}`}
        label={field.label}
        secure={field.type === 'password'}
        keyboardType={field.type === 'url' ? 'url' : undefined}
        placeholder={field.placeholder}
        help={field.help}
        editable={!blocked}
        autoComplete="off"
        autoCapitalize="none"
        value={form.values[field.name] ?? ''}
        palette={colors}
        onChangeText={value => form.setValue(field.name, value)} />)}
      {several ? uploads.map(file => <GroupedRow key={file.field} label={file.label} multiline palette={colors}
        detail={chosen[file.field] || undefined} accessory={picker(file)} />) : null}
      {linkRow(model.sourceLabel, model.website, model.websiteLinkProps)}
      {model.sourceLabel ? null : linkRow(model.docs?.label, model.docs?.url)}
      {linkRow(model.template?.label, model.template?.url)}
    </RowGroup>
    {uploads.length === 1 ? picker(uploads[0]) : null}
    {uploads.length === 1 && chosen[uploads[0].field] ? <GroupNote palette={colors}>{chosen[uploads[0].field]}</GroupNote> : null}
    {!auto ? <Button
      label={model.submitLabel || copy.submit}
      width="full"
      disabled={blocked || form.isSubmitting}
      busy={form.isSubmitting}
      onPress={submit} size="base" /> : null}
    {blocked ? <GroupNote tone="danger" palette={colors}>{model.blockedLabel || copy.blocked}</GroupNote> : null}
  </View>;
}

/**
 * Universal file-import surface for provider pages. The adapter supplies the
 * form transport (`onSubmit`), the native file picker (`pickFiles`) and URL
 * navigation; this component owns selection, preference-derived blocking and
 * the auto-submit state. `preferences` is the live `{ frequency, time, mode }`
 * object from the shared import-preferences card.
 *
 * Server model keys match the legacy island: `files`/`fileField`, `mediaTypes`,
 * `postFields`, `textFields`, `autoSubmit`, `allowedModes`/`defaultMode`.
 */
export function ProviderFileImportView(props) {
  return props.model?.sources ? <SourcedImport {...props} /> : <SingleImport {...props} />;
}

/**
 * A provider with more than one way to import: one card, one "Source" dropdown,
 * and the chosen source's own control. Frequency, time and mode come from the
 * shared import-preference card, never from a second set of fields here.
 * `onSubmit` also receives the chosen source's model.
 */
function SourcedImport(props) {
  const { model, preferences, palette = {}, title, onSubmit } = props;
  const colors = { ...defaultPalette, ...palette };
  const [source, setSource] = useState(model.default);
  // A source stays mounted once opened, so switching away keeps what was typed.
  const [opened, setOpened] = useState(() => [model.default]);
  const active = model.sources.find(item => item.value === source) || model.sources[0];
  const id = model.id || 'import';
  const heading = title || model.title;
  const chooser = model.sources.length > 1 ? <GroupedSelectRow
    key="source"
    id={`${id}-source`}
    label={model.sourcesLabel}
    value={active.value}
    options={model.sources.map(({ value, label }) => ({ value, label }))}
    palette={colors}
    onChange={event => {
      const next = event.target.value;
      setSource(next);
      setOpened(list => (list.includes(next) ? list : [...list, next]));
    }} /> : null;
  return <View>{model.sources.filter(item => item.value === active.value || opened.includes(item.value)).map(item => <View
    key={item.value}
    style={item.value === active.value ? null : styles.hidden}>
    <SingleImport {...props}
      title={heading}
      leading={item.value === active.value ? chooser : null}
      preferences={preferences ?? model.values}
      model={{ ...item.model, id: `${id}-${item.value}`, title: undefined }}
      onSubmit={payload => onSubmit?.(payload, item.model)} />
  </View>)}</View>;
}

function SingleImport({
  model = {},
  preferences: preferenceProp,
  onSubmit,
  onOpenUrl,
  onOpenHref,
  onConfirm,
  pickFiles,
  onPickError,
  onSubmitError,
  palette = {},
  chipPalette: chipPaletteProp = {},
  labels = {},
  title,
  leading,
  testID,
}) {
  const colors = { ...defaultPalette, ...palette };
  const chips = { ...chipPalette(colors), ...chipPaletteProp };
  const copy = { ...defaultLabels, ...(model.labels || {}), ...labels };
  const [preferences, setPreferences] = useState(
    () => normalizedPreferences(preferenceProp ?? model.values, model),
  );

  useEffect(() => {
    if (preferenceProp === undefined) return;
    setPreferences(normalizedPreferences(preferenceProp, model));
  }, [preferenceProp, model.values, model.allowedModes, model.defaultMode]);

  return <Form
    id={model.id || 'file-import-form'}
    action={model.action}
    csrf={model.csrf}
    returnTo={model.next}
    encType="multipart/form-data"
    defaultValues={initialValues(model, preferences)}
    onSubmit={onSubmit}
    onConfirm={onConfirm}
    testID={testID}
    accessibilityLabel={model.formLabel || model.description}>
    <FileImportBody
      title={title || model.title}
      leading={leading}
      model={model}
      preferences={preferences}
      copy={copy}
      colors={colors}
      chips={chips}
      pickFiles={pickFiles}
      onOpenUrl={onOpenUrl}
      onOpenHref={onOpenHref}
      onPickError={onPickError}
      onSubmitError={onSubmitError} />
  </Form>;
}

const styles = StyleSheet.create({
  hidden: { display: 'none' },
  stack: { gap: 12, minWidth: 0 },
});
