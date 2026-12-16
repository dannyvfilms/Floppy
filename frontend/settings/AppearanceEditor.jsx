import { uiLabels, uiMessage, uiText } from '../ui/uiText';
import React, { useEffect, useMemo, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { Icon } from '../ui/Icon';
import { IconButton } from '../ui/IconButton';
import { FormSaveBar } from '../ui/FormSaveBar';
import { SelectField } from '../ui/SelectField';
import { TextField } from '../ui/TextField';
import { ToggleChip } from '../ui/ToggleChip';

const defaultPalette = {
  background: '#18181b',
  surface: '#27272a',
  surfaceStrong: '#3f3f46',
  surfaceMuted: '#52525b',
  border: '#52525b',
  text: '#fafafa',
  textSecondary: '#d4d4d8',
  textMuted: '#a1a1aa',
  accent: '#6366f1',
  accentStrong: '#4f46e5',
  accentText: '#ffffff',
  danger: '#ef4444',
};

const defaultButtonPalette = {
  primary: { background: '#4f46e5', pressed: '#4338ca', hovered: '#4338ca', text: '#ffffff', border: 'transparent' },
  surface: { background: '#3f3f46', pressed: '#52525b', hovered: '#52525b', text: '#fafafa', border: '#3f3f46' },
  radius: 6,
};

const defaultLabels = uiLabels({
  title: 'Appearance',
  theme: 'Theme',
  themeHelp: 'Choose a starting point, then make it yours.',
  customPalette: 'Custom palette',
  detailPages: 'Detail pages',
  detailHelp: 'Keep useful sections visible and place them where you expect them.',
  pageType: 'Page type',
  shown: 'Shown',
  hidden: 'Hidden',
  moveUp: 'Move up',
  moveDown: 'Move down',
  save: 'Save appearance',
  saving: 'Saving…',
  savedTitle: 'All changes saved',
  savedCopy: 'Your appearance is up to date.',
  dirtyTitle: 'Unsaved changes',
  dirtyCopy: 'Changes apply after saving.',
  savingTitle: 'Saving appearance',
  savingCopy: 'Applying your appearance…',
  errorTitle: 'Could not save appearance',
  saveError: 'Check the highlighted settings and try again.',
  validationError: 'Some appearance settings need attention.',
  invalidColor: 'Enter a color like #10141f.',
});

const presetSwatches = {
  system: '#d4d4d8',
  light: '#f4f4f5',
  dark: '#3f3f46',
  catppuccin_mocha: '#cba6f7',
  dracula: '#bd93f9',
  nord: '#88c0d0',
  gruvbox: '#fabd2f',
  oled: '#000000',
  glass: '#a5b4fc',
  plex: '#e5a00d',
  projector: '#f59e0b',
  video_store: '#ef4444',
  custom: '#10b981',
};

// Only the server's fixed appearance labels are translated. Keys and palette
// values must round-trip unchanged when the editor saves.
function settingLabel(definition, key) {
  return definition.label ? uiText(definition.label) : key;
}

const hexColor = /^#[0-9a-fA-F]{6}$/;

function sameValues(left, right) {
  return JSON.stringify(left) === JSON.stringify(right);
}

function enabledKeys(layouts, familyKey, zoneKey) {
  return layouts?.[familyKey]?.[zoneKey] || [];
}

function orderedSections(sections, order) {
  return [...sections].sort((left, right) => {
    const leftIndex = order.indexOf(left.key);
    const rightIndex = order.indexOf(right.key);
    return (leftIndex < 0 ? 999 : leftIndex) - (rightIndex < 0 ? 999 : rightIndex);
  });
}

function canMove(order, sectionKey, direction) {
  const index = order.indexOf(sectionKey);
  return index >= 0 && index + direction >= 0 && index + direction < order.length;
}

function clampEffect(value, definition, direction = 1) {
  const step = definition.step || 1;
  const min = definition.min ?? 0;
  const max = definition.max ?? 100;
  return Math.min(max, Math.max(min, Number(value) + step * direction));
}

/**
 * Shared appearance and detail-layout editor. The caller owns the theme,
 * palette and layout values plus persistence; the component owns local
 * validation and the dirty/saving/error presentation.
 */
export function AppearanceEditor({
  swatches = {},
  themeIcon,
  SaveBar = FormSaveBar,
  presets = {},
  colors = {},
  effects = {},
  families = {},
  values = { theme: 'system', palette: {}, layouts: {} },
  initialValues,
  onChange,
  onSave,
  validate,
  labels,
  palette = {},
  buttonPalette = {},
  disabled = false,
}) {
  const copy = { ...defaultLabels, ...labels };
  const colors_ = { ...defaultPalette, ...palette };
  const icons = { ...colors_, surfaceHover: colors_.surfaceHover || colors_.surfaceMuted };
  const [saving, setSaving] = useState(false);
  const [localErrors, setLocalErrors] = useState({});
  const [localError, setLocalError] = useState('');
  const serialized = useMemo(() => JSON.stringify(values), [values]);
  const baseline = initialValues || values;
  const dirty = useMemo(() => !sameValues(values, baseline), [values, baseline]);
  const familyKeys = Object.keys(families);
  const [selectedFamily, setSelectedFamily] = useState(familyKeys[0] || '');
  const activeFamily = familyKeys.includes(selectedFamily) ? selectedFamily : familyKeys[0];
  const theme = values.theme || 'system';
  const paletteValues = values.palette || {};
  const layouts = values.layouts || {};

  useEffect(() => {
    setLocalError('');
    setLocalErrors({});
  }, [serialized]);

  function update(next) {
    onChange?.(next);
  }

  function setTheme(nextTheme) {
    update({ ...values, theme: nextTheme });
  }

  function setPalette(key, nextColor) {
    update({ ...values, palette: { ...paletteValues, [key]: nextColor } });
  }

  function stepEffect(key, direction) {
    const definition = effects[key] || {};
    update({
      ...values,
      palette: { ...paletteValues, [key]: clampEffect(paletteValues[key] ?? definition.default ?? 0, definition, direction) },
    });
  }

  function copyLayouts() {
    return Object.fromEntries(Object.entries(layouts).map(([familyKey, zones]) => [familyKey, { ...zones }]));
  }

  function toggleSection(familyKey, zoneKey, sectionKey) {
    const next = copyLayouts();
    const keys = enabledKeys(next, familyKey, zoneKey);
    next[familyKey] = next[familyKey] || {};
    next[familyKey][zoneKey] = keys.includes(sectionKey)
      ? keys.filter(key => key !== sectionKey)
      : [...keys, sectionKey];
    update({ ...values, layouts: next });
  }

  function moveSection(familyKey, zoneKey, sectionKey, direction) {
    const keys = enabledKeys(layouts, familyKey, zoneKey);
    if (!canMove(keys, sectionKey, direction)) return;
    const next = copyLayouts();
    const nextKeys = [...keys];
    const index = nextKeys.indexOf(sectionKey);
    [nextKeys[index], nextKeys[index + direction]] = [nextKeys[index + direction], nextKeys[index]];
    next[familyKey] = { ...(next[familyKey] || {}), [zoneKey]: nextKeys };
    update({ ...values, layouts: next });
  }

  function validateValues() {
    if (validate) return validate(values) || {};
    const problems = {};
    if (theme === 'custom') {
      Object.entries(colors).forEach(([key, definition]) => {
        const color = paletteValues[key] ?? definition.default;
        if (!hexColor.test(String(color || ''))) {
          problems[`color:${key}`] = `${settingLabel(definition, key)}: ${copy.invalidColor}`;
        }
      });
      Object.entries(effects).forEach(([key, definition]) => {
        const value = Number(paletteValues[key] ?? definition.default ?? 0);
        if (!Number.isFinite(value) || value < (definition.min ?? 0) || value > (definition.max ?? 100)) {
          problems[`effect:${key}`] = uiMessage("%(value_1)s is out of range.", settingLabel(definition, key));
        }
      });
    }
    return problems;
  }

  async function save() {
    if (saving || disabled) return;
    const problems = validateValues();
    if (Object.keys(problems).length) {
      setLocalErrors(problems);
      setLocalError(copy.validationError);
      return;
    }
    setLocalErrors({});
    setLocalError('');
    setSaving(true);
    try {
      await onSave?.({ values });
    } catch (reason) {
      setLocalError(reason?.message || copy.saveError);
    } finally {
      setSaving(false);
    }
  }

  const themeOptions = Object.entries(presets).map(([value, preset]) => ({
    value,
    label: settingLabel(preset, value),
    icon: <View style={[styles.swatch, { backgroundColor: presetSwatches[value] || colors_.accent, borderColor: colors_.border }]}>
      {swatches[value] ? <Icon spec={swatches[value]} size={16} /> : null}
    </View>,
  }));
  const colorEntries = Object.entries(colors);
  const effectEntries = Object.entries(effects);
  const family = activeFamily ? families[activeFamily] : null;
  const familyOptions = familyKeys.map(key => ({ value: key, label: settingLabel(families[key], key) }));

  return <View style={styles.form}>
    <View style={[styles.section, colors_.pageCards && { padding: 16, backgroundColor: colors_.surface, borderRadius: 8, gap: 16 }]}>
      <View style={[styles.sectionHeading, colors_.pageCards && { flexDirection: 'row', gap: 12, marginTop: 2.4 }]}>
        {themeIcon ? <View style={{ width: 32, height: 32, alignItems: 'center', justifyContent: 'center', borderRadius: 6, overflow: 'hidden' }}>
          <View style={[StyleSheet.absoluteFill, { backgroundColor: colors_.accentStrong, opacity: 0.12 }]} />
          <Icon spec={themeIcon} color={colors_.link} size={20} />
        </View> : null}
        <View style={{ gap: 4, flex: 1 }}>
        <Text role="heading" aria-level={3} style={[styles.sectionTitle, { color: colors_.text }, colors_.pageCards && { fontSize: 16, lineHeight: 24, fontWeight: '400' }]}>{copy.theme}</Text>
        <Text style={[styles.help, { color: colors_.textMuted }, colors_.pageCards && { fontSize: 11.2, lineHeight: 16.8 }]}>{copy.themeHelp}</Text>
        </View>
      </View>
      {themeOptions.length ? <SelectField id="appearance-theme" label={copy.theme} labelHidden
        options={themeOptions} value={theme} disabled={disabled} palette={colors_}
        filter leadingIcon={themeOptions.find(option => option.value === theme)?.icon}
        onChange={event => setTheme(event.target.value)} /> : null}

      {theme === 'custom' ? <View style={[styles.panel, { borderColor: colors_.border, backgroundColor: colors_.surface }]}>
        <Text style={[styles.panelTitle, { color: colors_.text }]}>{copy.customPalette}</Text>
        <View style={styles.colorGrid}>
          {colorEntries.map(([key, definition]) => {
            const value = String(paletteValues[key] ?? definition.default ?? '');
            const label = settingLabel(definition, key);
            return <View key={key} style={[styles.colorField, { backgroundColor: colors_.background }]}>
              <TextField label={label} accessibilityLabel={uiMessage('%(value_1)s color', label)}
                value={value} disabled={disabled} palette={colors_}
                onChangeText={next => setPalette(key, next)} error={localErrors[`color:${key}`]}
                trailing={<View style={[styles.colorSwatch, {
                  backgroundColor: hexColor.test(value) ? value : colors_.surfaceMuted, borderColor: colors_.border,
                }]} />} trailingWidth={36} />
            </View>;
          })}
        </View>
        <View style={styles.effectGrid}>
          {effectEntries.map(([key, definition]) => {
            const value = Number(paletteValues[key] ?? definition.default ?? 0);
            const label = settingLabel(definition, key);
            const error = localErrors[`effect:${key}`];
            const atMin = disabled || value <= (definition.min ?? 0);
            const atMax = disabled || value >= (definition.max ?? 100);
            return <View key={key} style={[styles.effectField, { backgroundColor: colors_.background }]}>
              <Text style={[styles.label, { color: colors_.textSecondary }]}>{label}</Text>
              <View style={styles.effectRow}>
                <IconButton label={uiMessage('Decrease %(value_1)s', label)} palette={icons}
                  disabled={atMin} dimmed={atMin} onPress={() => stepEffect(key, -1)} size={48}>
                  <Text accessible={false} style={[styles.stepText, { color: colors_.text }]}>−</Text>
                </IconButton>
                <Text style={[styles.effectValue, { color: error ? colors_.danger : colors_.textMuted }]}>
                  {value}{definition.unit || ''}
                </Text>
                <IconButton label={uiMessage('Increase %(value_1)s', label)} palette={icons}
                  disabled={atMax} dimmed={atMax} onPress={() => stepEffect(key, 1)} size={48}>
                  <Text accessible={false} style={[styles.stepText, { color: colors_.text }]}>+</Text>
                </IconButton>
              </View>
              {error ? <Text accessibilityRole="alert" style={[styles.help, { color: colors_.danger }]}>{error}</Text> : null}
            </View>;
          })}
        </View>
      </View> : null}
    </View>

    <View style={[styles.section, colors_.pageCards && { padding: 16, backgroundColor: colors_.surface, borderRadius: 8, gap: 16 }]}>
      <View style={styles.sectionHeading}>
        <Text role="heading" aria-level={3} style={[styles.sectionTitle, { color: colors_.text }]}>{copy.detailPages}</Text>
        <Text style={[styles.help, { color: colors_.textMuted }]}>{copy.detailHelp}</Text>
      </View>
      {familyOptions.length ? <SelectField
        iconChevron={Boolean(colors_.pageCards)}
        id="appearance-family"
        label={copy.pageType}
        options={familyOptions}
        value={activeFamily}
        disabled={disabled}
        palette={colors_}
        onChange={event => setSelectedFamily(event.target.value)}
      /> : null}
      {family ? Object.entries(family.zones || {}).map(([zoneKey, zone]) => {
        const order = enabledKeys(layouts, activeFamily, zoneKey);
        const sections = orderedSections(zone.sections || [], order);
        return <View key={zoneKey} style={[styles.zone, { borderColor: colors_.surfaceBorder || colors_.border, backgroundColor: colors_.panel || colors_.surface }, colors_.pageCards && { padding: 16, borderRadius: 12, gap: 8 }]}>
          <Text role="heading" aria-level={4} style={[styles.zoneTitle, { color: colors_.text }]}>{settingLabel(zone, zoneKey)}</Text>
          {sections.map(section => {
            const enabled = order.includes(section.key);
            const label = settingLabel(section, section.key);
            const upDisabled = disabled || !enabled || !canMove(order, section.key, -1);
            const downDisabled = disabled || !enabled || !canMove(order, section.key, 1);
            return <View key={section.key} style={[styles.sectionRow, colors_.pageCards && { flexDirection: 'row', alignItems: 'center', backgroundColor: colors_.surface, borderRadius: 8, padding: 12, gap: 12 }]}>
              <View style={[styles.sectionToggle, colors_.pageCards && { flex: 1 }]}>
                <ToggleChip
                  checkbox={Boolean(colors_.pageCards)}
                  value={enabled}
                  label={label}
                  offLabel={copy.hidden}
                  onLabel={copy.shown}
                  disabled={disabled}
                  palette={colors_}
                  onChange={() => toggleSection(activeFamily, zoneKey, section.key)}
                />
              </View>
              <View style={styles.moveRow}>
                <IconButton label={`${copy.moveUp}: ${label}`} palette={icons} size={48}
                  disabled={upDisabled} dimmed={upDisabled} onPress={() => moveSection(activeFamily, zoneKey, section.key, -1)}>
                  <Text accessible={false} style={[styles.moveText, { color: colors_.textMuted }]}>↑</Text>
                </IconButton>
                <IconButton label={`${copy.moveDown}: ${label}`} palette={icons} size={48}
                  disabled={downDisabled} dimmed={downDisabled} onPress={() => moveSection(activeFamily, zoneKey, section.key, 1)}>
                  <Text accessible={false} style={[styles.moveText, { color: colors_.textMuted }]}>↓</Text>
                </IconButton>
              </View>
            </View>;
          })}
        </View>;
      }) : null}
    </View>

    <SaveBar
      appearance={Boolean(colors_.pageCards)}
      dirty={dirty}
      saving={saving}
      disabled={disabled}
      error={localError}
      onSave={save}
      saveLabel={copy.save}
      labels={copy}
      palette={colors_}
      buttonPalette={{ ...defaultButtonPalette, ...buttonPalette }}
    />
  </View>;
}

const styles = StyleSheet.create({
  form: { gap: 20 },
  section: { gap: 12 },
  sectionHeading: { gap: 2 },
  sectionTitle: { fontSize: 15, fontWeight: '700' },
  help: { fontSize: 12, lineHeight: 17 },
  swatch: { width: 16, height: 16, borderRadius: 4, borderWidth: 1, overflow: 'hidden' },
  panel: { gap: 14, borderWidth: 1, borderRadius: 10, padding: 12 },
  panelTitle: { fontSize: 14, fontWeight: '600' },
  colorGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 10 },
  colorField: { flexGrow: 1, flexBasis: 150, gap: 6, borderRadius: 8, padding: 8 },
  label: { fontSize: 12, fontWeight: '600' },
  colorSwatch: { width: 22, height: 22, borderRadius: 5, borderWidth: 1 },
  effectGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 10 },
  effectField: { flexGrow: 1, flexBasis: 180, gap: 6, borderRadius: 8, padding: 8 },
  effectRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  stepText: { fontSize: 16, fontWeight: '700' },
  effectValue: { flex: 1, textAlign: 'center', fontSize: 12 },
  zone: { gap: 10, borderWidth: 1, borderRadius: 10, padding: 12 },
  zoneTitle: { fontSize: 14, fontWeight: '600' },
  sectionRow: { gap: 8, borderRadius: 8, paddingVertical: 2 },
  sectionToggle: { minWidth: 0 },
  moveRow: { flexDirection: 'row', gap: 6, justifyContent: 'flex-end' },
  moveText: { fontSize: 14, fontWeight: '700' },
});
