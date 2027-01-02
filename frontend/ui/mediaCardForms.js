import { ratingFormValues } from './ratingScaleModel.js';

export const ALL_LISTS = '';

function asString(value) {
  return value == null ? '' : String(value);
}

export function normalizeListsModel(payload) {
  const source = payload || {};
  const lists = (source.lists || []).map(list => ({
    id: asString(list.id),
    name: list.name || '',
    hasItem: Boolean(list.hasItem),
    tags: Array.isArray(list.tags) ? list.tags.filter(tag => typeof tag === 'string') : [],
  }));
  return {
    itemId: source.itemId ?? null,
    title: source.title || '',
    lists,
    tags: Array.isArray(source.tags) ? source.tags.filter(tag => typeof tag === 'string') : [],
    selectedTag: source.selectedTag || '',
    toggleUrl: source.toggleUrl || '',
    createUrl: source.createUrl || '',
    csrfToken: source.csrfToken || '',
  };
}

export function listsMembership(model) {
  return Object.fromEntries((model?.lists || []).map(list => [list.id, Boolean(list.hasItem)]));
}

export function listsCount(model, membership) {
  return (model?.lists || []).filter(list => membership?.[list.id]).length;
}

export function listsCountLabel(labels, count) {
  const template = count === 1 ? labels?.countOne : labels?.countMany;
  return asString(template || '%s').replace('%s', String(count));
}

export function visibleLists(model, tag) {
  const lists = model?.lists || [];
  if (!tag) return lists;
  const wanted = tag.toLowerCase();
  return lists.filter(list => list.tags.some(entry => entry.toLowerCase() === wanted));
}

export function applyListToggle(membership, listId, hasItem) {
  return { ...membership, [asString(listId)]: Boolean(hasItem) };
}

function normalizeField(field) {
  return {
    name: field.name,
    label: field.label || field.name,
    type: field.type || 'text',
    value: field.value ?? '',
    required: Boolean(field.required),
    options: (field.options || []).map(option => ({
      value: asString(option.value),
      label: option.label == null ? asString(option.value) : String(option.label),
    })),
    help: field.help || '',
    min: field.min ?? null,
    max: field.max ?? null,
    step: field.step ?? null,
    // 'minutes' marks a number the form shows as hrs and min.
    unit: field.unit || '',
    // The rating scale (5 or 10) a score picker offers; the value stays on the stored 0-10 scale.
    scaleMax: field.scaleMax || null,
    // A custom rating scale: {id, name, criteria, values, computed, manual}. The score row becomes a button.
    ratingScale: field.ratingScale || null,
    placeholder: field.placeholder || '',
    // Date fields carry their shortcuts (Just Finished, Start Now, Release
    // Date) and copy-from-the-other-date wiring; dropping them hides those
    // buttons from every Track dialog.
    quickActions: Array.isArray(field.quickActions) ? field.quickActions : [],
    suggestionDate: field.suggestionDate || '',
    suggestionLabel: field.suggestionLabel || '',
    suggestionExtras: Array.isArray(field.suggestionExtras) ? field.suggestionExtras : [],
    runtimeMinutes: field.runtimeMinutes ? String(field.runtimeMinutes) : '',
    copyFrom: field.copyFrom || '',
    copyFromLabel: field.copyFromLabel || '',
    copyEmptyMessage: field.copyEmptyMessage || '',
  };
}

export function normalizeTrackForm(payload) {
  const source = payload || {};
  const fields = (source.fields || []).map(normalizeField);
  if (source.notes && source.notes.value != null) {
    fields.push(normalizeField({
      name: 'notes',
      label: source.notes.label || 'Notes',
      type: 'textarea',
      value: source.notes.value,
      help: source.notes.help || '',
    }));
  }
  return {
    mediaType: source.mediaType || '',
    runtimeLookupUrl: source.runtimeLookupUrl || '',
    runtimeLibraryType: source.runtimeLibraryType || '',
    variant: source.variant || '',
    title: source.title || '',
    subtitle: source.titleSubtitle || source.subtitle || '',
    formId: source.formId || '',
    instanceId: source.instanceId ?? null,
    isNew: source.isNew,
    action: source.action || '',
    deleteAction: source.deleteAction || '',
    playDeleteUrl: source.playDeleteUrl,
    playDeleteLabel: source.playDeleteLabel,
    csrfToken: source.csrfToken || '',
    fields,
    review: source.review ? {
      visibility: source.review.visibility || 'private',
      spoilers: Boolean(source.review.spoilers),
      url: source.review.url || '',
    } : null,
    // Who else watched it: { selected: [{ id, name, always }] }, or null where nobody else has an account.
    people: source.people || null,
    // The entry being edited, { type, id }; the native save shares it with those people.
    entry: source.entry || null,
    hidden: source.hidden || {},
    submitLabel: source.submitLabel || 'Save',
    secondaryActions: (source.secondaryActions || []).map(action => ({
      key: asString(action.key),
      label: asString(action.label),
      tone: action.tone || 'surface',
      url: action.url || '',
      body: action.body || {},
    })),
    target: source.target || '',
    swap: source.swap || 'none',
    legacyIds: (source.legacyIds || []).map(asString).filter(Boolean),
    deleteLabel: source.deleteLabel || 'Delete',
    trackTime: Boolean(source.trackTime),
    use12Hour: source.use12Hour,
    labels: source.labels || {},
    repeatIdentity: source.repeatIdentity || null,
    tabs: (source.tabs || []).map(tab => ({ ...tab })),
  };
}

export function initialTrackValues(model) {
  const values = Object.fromEntries((model?.fields || []).map(field => [field.name, field.value ?? '']));
  const scored = (model?.fields || []).find(field => field.ratingScale);
  if (model?.people) values.watched_with = model.people.selected || [];
  if (model?.review) {
    values.review_visibility = model.review.visibility;
    values.review_contains_spoilers = model.review.spoilers;
  }
  return scored ? { ...values, ...ratingFormValues(scored.ratingScale) } : values;
}

export function validateTrackValues(model, values, labels = {}) {
  const errors = {};
  for (const field of model?.fields || []) {
    const value = values?.[field.name];
    const empty = value === '' || value == null;
    if (field.required && empty) {
      errors[field.name] = asString(labels.required || '%s is required.').replace('%s', field.label);
      continue;
    }
    if (!empty && field.type === 'number') {
      const number = Number(value);
      if (Number.isNaN(number)) {
        errors[field.name] = asString(labels.invalidNumber || 'Enter a number.');
      } else if (field.min != null && number < Number(field.min)) {
        errors[field.name] = asString(labels.minimum || 'Must be at least %s.').replace('%s', String(field.min));
      } else if (field.max != null && number > Number(field.max)) {
        errors[field.name] = asString(labels.maximum || 'Must be at most %s.').replace('%s', String(field.max));
      }
    }
  }
  if (values?.start_date && values?.end_date && values.start_date > values.end_date) {
    errors.end_date = labels.dateOrder || 'End date must be on or after the start date.';
  }
  return errors;
}

export function normalizeBulkEpisodeForm(payload) {
  const source = payload || {};
  return {
    formId: source.formId || '',
    action: source.action || '',
    csrfToken: source.csrfToken || '',
    trackTime: Boolean(source.trackTime),
    use12Hour: source.use12Hour,
    hidden: source.hidden || {},
    values: source.values || {},
    domain: source.domain || {},
    seasonOptions: source.seasonOptions || [],
    writeModeOptions: source.writeModeOptions || [],
    distributionModeOptions: source.distributionModeOptions || [],
    submitLabel: source.submitLabel || 'Save plays',
    notice: source.notice || '',
    errors: source.errors || {},
    labels: source.labels || {},
  };
}

// Score typed on the viewer's scale (5 or 10) in tenths, as the web form allows (step 0.1);
// a decimal comma ("7,5") reads as a point. Text that is not a number yet ("7,") stays as
// typed, so the form's number check can name it, until it parses.
export function scoreInputToStored(text, scaleMax) {
  const typed = String(text ?? '').trim().replace(',', '.');
  if (typed === '') return '';
  if (!/^\d*\.?\d+$/.test(typed)) return typed;
  return String(Number((Number(typed) * 10 / scaleMax).toFixed(1)));
}
