import { Dialog } from './controls/Dialog';
import React, { useEffect, useState, useRef } from 'react';
import { View } from 'react-native';
import { TrackForm } from './TrackForm';
import { changeValue, chooseWhen, lateRuntime, openWhen } from './trackWhen';
import { themePalette } from './themePalette';

const DEFAULT_PALETTE = themePalette(['background', 'surface', 'border', 'text', 'textMuted'], {
  backdrop: 'rgba(0, 0, 0, 0.65)',
});

export { parseTrackDurationMinutes } from './trackDuration';

function repeatActionsFor(model, onSaveAsNew, onRewatch, onSecondaryAction) {
  const repeat = model?.repeatIdentity || {};
  const actions = [];
  if (repeat.canSaveAsNew) {
    actions.push({
      key: 'save-as-new',
      tone: 'primary',
      label: repeat.saveAsNewLabel || 'Save as new entry',
      onPress: values => onSaveAsNew?.(values),
    });
  }
  if (repeat.rewatchLabel) {
    actions.push({
      key: 'rewatch',
      label: repeat.rewatchLabel,
      tone: 'surface',
      needsSince: repeat.rewatchAction === 'start',
      onPress: values => onRewatch?.(repeat.rewatchAction, values),
    });
  }
  for (const action of model?.secondaryActions || []) {
    actions.push({
      key: action.key,
      label: action.label,
      tone: action.tone || 'surface',
      onPress: values => onSecondaryAction?.(action, values),
    });
  }
  return actions;
}

export function TrackDialog({
  open = false,
  model,
  values = {},
  errors = {},
  status = 'ready',
  serverError = '',
  busy = false,
  labels = {},
  palette: suppliedPalette,
  tabs = [],
  generalPrefix,
  onChange,
  onSubmit,
  onDelete,
  onRetry,
  onClose,
  onRetryTabs,
  onTagToggle,
  onTagCreate,
  onArtworkSave,
  onMetadataSave,
  onDiscoverToggle,
  onShareLink,
  onSaveAsNew,
  onRewatch,
  onSecondaryAction,
  onSearchPeople,
  embedded = false,
  grouped = false,
  groupedContent = false,
  renderSelectPicker,
  renderMonthYearWheels,
  renderTimeWheels,
  renderNumberWheel,
  renderSheet,
  activeTab: controlledTab,
  onTabChange,
  railTabs = false,
  maxWidth = 720,
  showHeader,
  now = () => new Date(),
}) {
  const palette = { ...DEFAULT_PALETTE, ...(suppliedPalette || {}) };
  const [localTab, setLocalTab] = useState('general');
  // A host with its own tab control (the iOS rail menu) owns the tab through activeTab/onTabChange.
  const activeTab = controlledTab ?? localTab;
  const setActiveTab = id => { setLocalTab(id); onTabChange?.(id); };
  // The rules in trackWhen.js decide what an edit or a When choice sets; this only applies them.
  const [when, setWhen] = useState(() => openWhen(model, values, now()).state);
  // Edits can arrive faster than the form redraws (quick typing on a phone), so each one starts from the
  // newest values rather than the ones last drawn.
  const latest = useRef(when);
  const current = useRef(values);
  current.current = values;
  // The rows a choice changed for the person, so the form can point them out.
  const [changed, setChanged] = useState([]);

  function apply({ state, patch }, edited) {
    const names = Object.keys(patch).filter(name => name === edited || (current.current[name] ?? '') !== (patch[name] ?? ''));
    latest.current = state;
    current.current = { ...current.current, ...patch };
    setWhen(state);
    setChanged(names.filter(name => name !== edited));
    names.forEach(name => onChange?.(name, patch[name] ?? ''));
  }

  useEffect(() => {
    if (!open || !model) return;
    setActiveTab('general');
    apply(openWhen(model, values, now()));
    setChanged([]);
    // Start over only when a different form is opened.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, model?.formId, model?.instanceId, model?.title]);

  const runtime = (model?.fields || []).find(field => field.name === 'end_date')?.runtimeMinutes || '';
  useEffect(() => {
    if (!open || !runtime) return;
    const late = lateRuntime(latest.current, model, current.current);
    if (Object.keys(late.patch).length) apply(late);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runtime]);

  const change = (name, value) => apply(changeValue(name, value, latest.current, model, current.current, now()), name);
  const choose = choice => apply(chooseWhen(choice, latest.current, model, current.current, now()));

  const repeatActions = repeatActionsFor(
    model, onSaveAsNew, onRewatch, onSecondaryAction,
  );
  const requestClose = onClose ? () => { if (!busy) onClose(); } : undefined;

  const form = <TrackForm
    model={model}
    values={values}
    errors={errors}
    status={status}
    serverError={serverError}
    busy={busy}
    labels={labels}
    palette={palette}
    tabs={tabs}
    generalPrefix={generalPrefix}
    activeTab={activeTab}
    onTabChange={setActiveTab}
    railTabs={railTabs}
    onChange={change}
    when={when}
    onWhen={choose}
    changed={changed}
    onSearchPeople={onSearchPeople}
    onSubmit={onSubmit}
    onDelete={onDelete}
    onRetry={onRetry}
    onClose={requestClose}
    onRetryTabs={onRetryTabs}
    onTagToggle={onTagToggle}
    onTagCreate={onTagCreate}
    onArtworkSave={onArtworkSave}
    onMetadataSave={onMetadataSave}
    onDiscoverToggle={onDiscoverToggle}
    onShareLink={onShareLink}
    secondaryActions={repeatActions}
    showHeader={showHeader === undefined ? !embedded : showHeader}
    embedded={embedded}
    grouped={grouped}
groupedContent={groupedContent}
    renderSelectPicker={renderSelectPicker}
    renderMonthYearWheels={renderMonthYearWheels}
    renderTimeWheels={renderTimeWheels}
    renderNumberWheel={renderNumberWheel} renderSheet={renderSheet} />;

  if (embedded) return form;

  return <Dialog open={open} presentation="editor" editorMaxWidth={maxWidth} title={model?.title || labels.title || 'Tracking'}
    onClose={requestClose} palette={palette}><View style={{ flexShrink: 1 }}>{form}</View></Dialog>;
}
