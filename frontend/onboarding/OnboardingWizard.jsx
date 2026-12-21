import { uiMessage, uiText } from '../ui/uiText';
import React from 'react';
import { Image, Pressable, StyleSheet, Text, useWindowDimensions, View } from 'react-native';
import { Chip } from '../settings/Chip';
import { SettingsCard } from '../settings/SettingsCard';
import { Button } from '../ui/Button';
import { GroupedSwitchRow, RowGroup } from '../ui/GroupedRows';
import { EditorActions, FormError } from '../ui/MediaCardFormControls';
import { SelectField } from '../ui/SelectField';
import { SetupGuide } from '../ui/SetupGuide';
import { TextField } from '../ui/TextField';
import { Icon } from '../ui/Icon';
import { ReorderList } from '../ui/ReorderList';
import { ToggleChip } from '../ui/ToggleChip';

const defaultPalette = {
  background: '#18181b',
  surface: '#27272a',
  surfaceStrong: '#3f3f46',
  surfaceMuted: '#52525b',
  border: '#3f3f46',
  text: '#fafafa',
  textSecondary: '#d4d4d8',
  textMuted: '#a1a1aa',
  accent: '#6366f1',
  accentStrong: '#4f46e5',
  accentText: '#ffffff',
  success: '#10b981',
  warning: '#f59e0b',
  danger: '#ef4444',
  badgeBorder: '#52525b',
  badgeBackground: '#3f3f46',
  badgeText: '#d4d4d8',
  badgeHover: '#52525b',
  radius: 8,
  focusStyle: {},
};

const defaultButtons = {
  primary: { background: '#4f46e5', pressed: '#4338ca', hovered: '#4338ca', text: '#ffffff', border: 'transparent' },
  surface: { background: '#3f3f46', pressed: '#52525b', hovered: '#52525b', text: '#fafafa', border: '#3f3f46' },
  'danger-solid': { background: '#dc2626', pressed: '#b91c1c', hovered: '#b91c1c', text: '#ffffff', border: 'transparent' },
  'ghost-danger': { background: 'transparent', pressed: 'rgba(239, 68, 68, 0.18)', hovered: 'rgba(239, 68, 68, 0.18)', text: '#f87171', border: 'transparent' },
  radius: 6,
  focusStyle: {},
};

const statusLabels = {
  not_started: uiText('Not started'),
  in_progress: uiText('In progress'),
  completed: uiText('Completed'),
};

const runLabels = {
  queued: uiText('Queued'),
  running: uiText('Importing…'),
  completed: uiText('Done'),
  failed: uiText('Failed'),
  cancelled: uiText('Cancelled'),
};

function resolveColors(palette) {
  return { ...defaultPalette, ...(palette || {}) };
}

function resolveButtons(palette) {
  return { ...defaultButtons, ...(palette || {}) };
}

function toneChip(colors, tone) {
  if (tone === 'success') {
    return { ...colors, badgeBorder: colors.success, badgeBackground: 'rgba(16, 185, 129, 0.16)', badgeText: '#a7f3d0' };
  }
  if (tone === 'warning') {
    return { ...colors, badgeBorder: colors.warning, badgeBackground: 'rgba(245, 158, 11, 0.16)', badgeText: '#fde68a' };
  }
  if (tone === 'danger') {
    return { ...colors, badgeBorder: colors.danger, badgeBackground: 'rgba(239, 68, 68, 0.16)', badgeText: '#fecaca' };
  }
  if (tone === 'accent') {
    return { ...colors, badgeBorder: colors.accent, badgeBackground: 'rgba(99, 102, 241, 0.16)', badgeText: '#c7d2fe' };
  }
  return { ...colors, badgeBorder: colors.surfaceMuted, badgeBackground: colors.surfaceStrong, badgeText: colors.textSecondary };
}

function progressChip(colors, state) {
  if (state === 'active') {
    return { ...colors, badgeBorder: colors.accentStrong, badgeBackground: colors.accentStrong, badgeText: colors.accentText };
  }
  if (state === 'completed') {
    return { ...colors, badgeBorder: colors.surfaceMuted, badgeBackground: colors.surfaceStrong, badgeText: colors.textSecondary };
  }
  return { ...colors, badgeBorder: colors.border, badgeBackground: 'transparent', badgeText: colors.textMuted };
}

function runTone(status) {
  if (status === 'completed') return 'success';
  if (status === 'running') return 'accent';
  if (status === 'failed') return 'danger';
  if (status === 'cancelled') return 'warning';
  return 'neutral';
}

function SourceIdentity({ source, colors }) {
  const initial = String(source?.name || source?.slug || '?').slice(0, 1).toUpperCase();
  return <View style={styles.sourceIdentity}>
    {source.logo ? <Image source={{ uri: source.logo }} style={{ width: 24, height: 24 }} resizeMode="contain" accessible={false} /> : <View style={[styles.avatar, { backgroundColor: colors.surfaceStrong, borderColor: colors.surfaceMuted }]}>
      <Text style={[styles.avatarText, { color: colors.textSecondary }]}>{initial}</Text>
    </View>}
    <View style={styles.sourceCopy}>
      <Text style={[styles.sourceName, { color: colors.text }]}>{source?.name || source?.slug}</Text>
      {source?.description ? <Text style={[styles.sourceDescription, { color: colors.textMuted }]}>{source.description}</Text> : null}
    </View>
  </View>;
}

export function OnboardingNotice({ tone = 'info', title, children, palette }) {
  const colors = resolveColors(palette);
  const color = tone === 'error' ? colors.danger : tone === 'success' ? colors.success : colors.accent;
  const background = tone === 'error'
    ? 'rgba(239, 68, 68, 0.12)'
    : tone === 'success'
      ? 'rgba(16, 185, 129, 0.12)'
      : 'rgba(99, 102, 241, 0.12)';
  const fallbackTitle = tone === 'error' ? uiText('Could not continue') : tone === 'success' ? uiText('Saved') : uiText('Setup status');
  return <View accessibilityLiveRegion="polite" style={[styles.notice, { borderColor: color, backgroundColor: background }]}>
    <Text style={[styles.noticeTitle, { color }]}>{title || fallbackTitle}</Text>
    {children ? <Text style={[styles.noticeCopy, { color: colors.textSecondary }]}>{children}</Text> : null}
  </View>;
}

export function OnboardingWizard({
  steps = [],
  activeStep,
  completedSteps = [],
  title,
  explanation,
  children,
  footer,
  status = 'in_progress',
  blocked = false,
  blockedTitle,
  blockedMessage,
  notice,
  saveLabel = uiText('Save & finish later'),
  onSaveAndFinish,
  palette,
  buttonPalette,
  standalone = false,
  heroSource,
  progressArrowIcon,
}) {
  const colors = resolveColors(palette);
  const buttons = resolveButtons(buttonPalette);
  const { width } = useWindowDimensions();

  if (blocked) {
    return <SettingsCard title={blockedTitle || uiText('Guided setup unavailable')} badge={uiText("Blocked")} palette={toneChip(colors, 'warning')}>
      <Text style={[styles.body, { color: colors.textSecondary }]}>
        {blockedMessage || uiText('Guided setup is not available for this account.')}
      </Text>
    </SettingsCard>;
  }

  if (standalone) return <View style={{ gap: 24, minWidth: 0 }}>
    <View style={{ gap: 12 }}>
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', columnGap: 8, rowGap: 12 }}>
        {steps.map((step, index) => <View key={step.slug} style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
          <View style={{ paddingHorizontal: 8, paddingVertical: 4, borderRadius: 6,
            backgroundColor: step.slug === activeStep ? colors.accentStrong : completedSteps.includes(step.slug) ? colors.surfaceStrong : 'transparent' }}>
            <Text style={{ color: step.slug === activeStep ? colors.accentText : colors.textMuted, fontSize: 12, lineHeight: 16 }}>{step.label}</Text>
          </View>
          {index < steps.length - 1 && progressArrowIcon ? <Icon spec={progressArrowIcon} color={colors.textMuted} size={10} /> : null}
        </View>)}
      </View>
      {onSaveAndFinish && status !== 'completed'
        ? <Button label={saveLabel} tone="surface" onPress={onSaveAndFinish} palette={buttons} />
        : null}
    </View>
    {notice ? <OnboardingNotice tone={notice.tone} title={notice.title} palette={colors}>{notice.text}</OnboardingNotice> : null}
    <View style={{ backgroundColor: colors.surface, borderRadius: colors.radius, padding: width >= 768 ? 32 : 24,
      flexDirection: width >= 768 ? 'row' : 'column', gap: width >= 768 ? 32 : 24 }}>
      <View style={{ width: width >= 768 ? '33.333%' : '100%', gap: 16 }}>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 12 }}>
          {heroSource ? <Image source={heroSource} style={{ width: 52, height: 42, borderRadius: 8 }} resizeMode="contain" accessible={false} /> : null}
          <Text role="heading" aria-level={1} style={{ color: colors.text, fontSize: 18, lineHeight: 28, fontWeight: '700', flexShrink: 1 }}>{title}</Text>
        </View>
        {typeof explanation === 'string' ? <View style={{ gap: 12 }}>{explanation.split('\n\n').map((paragraph, index) =>
          <Text key={index} style={{ color: colors.textMuted, fontSize: 14, lineHeight: 20 }}>{paragraph}</Text>)}</View> : explanation}
      </View>
      <View style={{ flex: width >= 768 ? 1 : undefined, minWidth: 0,
        borderLeftWidth: width >= 768 ? 1 : 0, borderLeftColor: colors.border, paddingLeft: width >= 768 ? 32 : 0 }}>
        {children}
        {footer || null}
      </View>
    </View>
  </View>;

  return <View style={styles.stack}>
    <View style={styles.progressHeader}>
      <View style={styles.progressChips}>
        {steps.map((step, index) => {
          const state = step.slug === activeStep ? 'active' : completedSteps.includes(step.slug) ? 'completed' : 'upcoming';
          return <View key={step.slug} style={styles.progressItem}>
            <Chip label={step.label} palette={progressChip(colors, state)} />
            {index < steps.length - 1 ? <Text style={[styles.progressArrow, { color: colors.textMuted }]}>›</Text> : null}
          </View>;
        })}
      </View>
      {onSaveAndFinish && status !== 'completed'
        ? <Button label={saveLabel} tone="surface" onPress={onSaveAndFinish} palette={buttons} />
        : null}
    </View>
    {notice ? <OnboardingNotice tone={notice.tone} title={notice.title} palette={colors}>{notice.text}</OnboardingNotice> : null}
    <SettingsCard title={title} badge={status === 'in_progress' ? undefined : statusLabels[status]} palette={colors}>
      {explanation ? <View style={styles.explanation}>
        {typeof explanation === 'string'
          ? <Text style={[styles.body, { color: colors.textMuted }]}>{explanation}</Text>
          : explanation}
      </View> : null}
      {children}
      {footer ? <View style={[styles.footer, { borderColor: colors.border }]}>{footer}</View> : null}
    </SettingsCard>
  </View>;
}

export function OnboardingMediaTypesStep({
  options = [],
  selected = [],
  onToggle,
  onContinue,
  onSkip,
  error,
  busy = false,
  palette,
  buttonPalette,
  dragIcon,
  onMove,
}) {
  const colors = resolveColors(palette);
  const buttons = resolveButtons(buttonPalette);
  return <View style={styles.section}>
    {dragIcon ? <ReorderList items={options} keyForItem={option => option.value} labelForItem={option => option.label}
      onMove={onMove} icon={dragIcon} palette={colors} disabled={busy} gap={12}
      renderItem={(option, index, handle) => <View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between',
        minHeight: 44, padding: 12, gap: 8, borderRadius: 6, backgroundColor: colors.surfaceStrong }}>
        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8, flexShrink: 1 }}>
          {handle}
          {option.icon ? <Icon spec={option.icon} color={colors.textMuted} size={20} /> : null}
          <Text style={{ color: colors.textSecondary, fontSize: 14, lineHeight: 20, flexShrink: 1 }}>{option.label}</Text>
        </View>
        <ToggleChip label={option.label} labelHidden value={selected.includes(option.value)} onChange={() => onToggle?.(option.value)}
          disabled={busy} palette={{ ...colors, pageCards: true }} />
      </View>} /> : <RowGroup palette={colors}>
      {options.map(option => <GroupedSwitchRow key={option.value} label={option.label}
        value={selected.includes(option.value)} onValueChange={() => onToggle?.(option.value)}
        disabled={busy} palette={colors} />)}
    </RowGroup>}
    <FormError message={error} palette={colors} />
    <EditorActions label={uiText("Continue")} cancelLabel={uiText("I'll choose later")}
      onSubmit={onContinue} onCancel={onSkip} busy={busy} palette={{ ...colors, ...buttons }} />
  </View>;
}

export function OnboardingMetadataStep({
  suggestions = [],
  values = {},
  onChange,
  onSkip,
  onContinue,
  onOpenDocs,
  busy = false,
  error,
  palette,
  buttonPalette,
}) {
  const colors = resolveColors(palette);
  const buttons = resolveButtons(buttonPalette);
  const nested = { ...colors, background: colors.surfaceStrong, border: colors.surfaceMuted };
  return <View style={styles.section}>
    {suggestions.length ? suggestions.map(suggestion => <SettingsCard key={suggestion.slug}
      title={suggestion.label} badge={suggestion.badge} palette={nested}>
      <Text style={[styles.body, { color: colors.textSecondary }]}>{suggestion.why}</Text>
      <Pressable accessibilityRole="link" accessibilityLabel={uiMessage("Get a %(value_1)s key", suggestion.label)}
        onPress={() => onOpenDocs?.(suggestion)} style={styles.textLink}>
        <Text style={[styles.linkText, { color: colors.accent }]}>{uiText("Get a key")}</Text>
      </Pressable>
      <View style={styles.fields}>
        {(suggestion.fields || []).map(field => {
          const key = `${suggestion.slug}-${field.name}`;
          return <TextField key={key} id={key} name={field.name} label={field.label}
            type={field.secret ? 'password' : 'text'} value={values[key] || ''}
            onChangeText={text => onChange?.(key, text)} palette={colors} />;
        })}
      </View>
    </SettingsCard>) : <Text style={[styles.body, { color: colors.textMuted }]}>{uiText("Nothing to add for the media types you picked.")}</Text>}
    <FormError message={error} palette={colors} />
    <EditorActions label={uiText("Continue")} cancelLabel={uiText("Skip for now")}
      onSubmit={onContinue} onCancel={onSkip} busy={busy} palette={{ ...colors, ...buttons }} />
  </View>;
}

export function OnboardingServicesStep({
  mediaTypeLabel,
  stepNumber,
  stepTotal,
  candidates = [],
  selected = [],
  onToggle,
  onNext,
  isLast = false,
  busy = false,
  palette,
  buttonPalette,
}) {
  const colors = resolveColors(palette);
  const buttons = resolveButtons(buttonPalette);
  return <View style={styles.section}>
    <Text style={[styles.meta, { color: colors.textMuted }]}>
      {uiMessage("Step %(value_1)s of %(value_2)s · %(value_3)s", stepNumber, stepTotal, mediaTypeLabel)}
    </Text>
    {candidates.length ? <RowGroup palette={colors}>
      {candidates.map(source => <GroupedSwitchRow key={source.slug} label={source.name} help={source.description}
        value={selected.includes(source.slug)} onValueChange={() => onToggle?.(source.slug)}
        disabled={busy} palette={colors} />)}
    </RowGroup> : <Text style={[styles.body, { color: colors.textMuted }]}>
      {uiMessage("No dedicated services yet for %(value_1)s. You can always bring in existing data with a backup or CSV import later.", String(mediaTypeLabel).toLowerCase())}
    </Text>}
    <Text style={[styles.hint, { color: colors.textMuted }]}>{uiText("Shared services stay selected across media types.")}</Text>
    <EditorActions label={isLast ? uiText('Continue') : uiText('Next')} busy={busy} onSubmit={onNext} palette={{ ...colors, ...buttons }} />
  </View>;
}

export function OnboardingSummaryStep({
  mediaTypeCount = 0,
  selectedSources = [],
  connectedSources = [],
  onLater,
  onSetupNow,
  palette,
  buttonPalette,
}) {
  const colors = resolveColors(palette);
  const buttons = resolveButtons(buttonPalette);
  return <View style={styles.section}>
    {selectedSources.length ? <View style={styles.optionList}>
      {selectedSources.map(source => <View key={source.slug} style={[styles.sourceRow, { borderColor: colors.border, backgroundColor: colors.surfaceStrong }]}>
        <SourceIdentity source={source} colors={colors} />
        <Chip label={connectedSources.includes(source.slug) ? uiText('Connected') : uiText('Selected')}
          palette={toneChip(colors, connectedSources.includes(source.slug) ? 'success' : 'neutral')} />
      </View>)}
    </View> : <Text style={[styles.body, { color: colors.textMuted }]}>{uiText("You didn't pick any services to connect, that's fine, you can add them anytime from Settings > Import.")}</Text>}
    <EditorActions label={uiText("Set up now")} cancelLabel={uiText("Set up later")} disabled={!selectedSources.length}
      onSubmit={onSetupNow} onCancel={onLater} palette={{ ...colors, ...buttons }} />
  </View>;
}

export function OnboardingServiceSetupStep({
  source,
  remainingCount = 0,
  showRemainingCount = true,
  values = {},
  onChange,
  onConnect,
  onSkip,
  busy = false,
  error,
  traktConfigured = true,
  traktProfile = 'public',
  onTraktProfileChange,
  uploadName,
  device = {},
  onStartDevice,
  onCheckDevice,
  onOpenImport,
  oauthContent,
  deviceContent,
  palette,
  buttonPalette,
}) {
  const colors = resolveColors(palette);
  const buttons = resolveButtons(buttonPalette);
  if (!source) return null;
  const variant = !source.inlineSupported ? 'device'
    : source.slug === 'trakt' ? 'trakt'
      : source.isOauth ? 'oauth'
        : source.uploadFieldName ? 'upload'
          : 'form';
  const fieldPalette = colors;
  const traktOptions = [
    { value: 'public', label: uiText('Public profile'), disabled: !traktConfigured },
    { value: 'private', label: uiText('Private profile (OAuth)'), disabled: !traktConfigured },
    { value: 'csv', label: uiText('Data export file') },
  ];

  return <View style={styles.section}>
    {showRemainingCount ? <Text style={[styles.meta, { color: colors.textMuted }]}>
      {uiMessage("Services left to connect: %(value_1)s.", remainingCount)}
    </Text> : null}
    <View style={[styles.setupPanel, { borderColor: colors.border, backgroundColor: colors.surfaceStrong }]}>
      <SourceIdentity source={source} colors={colors} />
      <Text style={[styles.body, { color: colors.textMuted }]}>{source.setupCopy}</Text>
      {variant === 'form' ? <View style={styles.fields}>
        {(source.connectFields || []).map(field => <TextField key={field.name} id={`${source.slug}-${field.name}`}
          label={field.label} name={field.name} type={field.type === 'password' ? 'password' : 'text'}
          value={values[field.name] || ''} onChangeText={text => onChange?.(field.name, text)}
          palette={fieldPalette} />)}
        <Button label={uiText("Connect")} busy={busy} onPress={onConnect} palette={buttons} />
      </View> : null}
      {variant === 'oauth' ? oauthContent || <View style={styles.fields}>
        <Button label={uiMessage("Connect %(value_1)s", source.name)} busy={busy} width="full" onPress={onConnect} palette={buttons} />
        <Text style={[styles.hint, { color: colors.textMuted }]}>
          {uiMessage("You will be sent to %(value_1)s to sign in, then brought right back here.", source.name)}
        </Text>
      </View> : null}
      {variant === 'upload' ? <View style={styles.fields}>
        <Button label={uploadName ? uiMessage("Selected %(value_1)s", uploadName) : uiText('Select File')} busy={busy} onPress={onConnect} palette={buttons} />
        <Text style={[styles.hint, { color: colors.textMuted }]}>{uiMessage("Accepted file: %(value_1)s", source.uploadAccept || '.csv')}</Text>
      </View> : null}
      {variant === 'trakt' ? <View style={styles.fields}>
        <SelectField id="trakt-profile" label={uiText("Profile")} options={traktOptions} value={traktProfile}
          onChange={event => onTraktProfileChange?.(event.target.value)} palette={fieldPalette} />
        {!traktConfigured ? <Text style={[styles.hint, { color: colors.warning }]}>{uiText("Profile imports need TRAKT_API configured (VIP-only). Use a data export instead.")}</Text> : null}
        {traktProfile === 'public' ? <View style={styles.fields}>
          <TextField id="trakt-public-user" label={uiText("Public Trakt username")} name="user"
            value={values.user || ''} onChangeText={text => onChange?.('user', text)} palette={fieldPalette} />
          <Button label={uiText("Import")} busy={busy} onPress={onConnect} palette={buttons} />
        </View> : null}
        {traktProfile === 'private' ? oauthContent || <Button label={uiText("Connect with Trakt")} busy={busy} width="full"
          onPress={onConnect} palette={buttons} /> : null}
        {traktProfile === 'csv' ? <View style={styles.fields}>
          <Button label={uploadName ? uiMessage("Selected %(value_1)s", uploadName) : uiText('Select Export File')} busy={busy}
            onPress={onConnect} palette={buttons} />
          <Text style={[styles.hint, { color: colors.textMuted }]}>{uiText("Accepted files: .zip, .json, .csv")}</Text>
        </View> : null}
      </View> : null}
      {variant === 'device' ? deviceContent || <View style={styles.fields}>
        {!device.started ? <View style={styles.fields}>
          <TextField id="device-server-url" label={uiText("Server URL")} name="server_url"
            type="url" value={values.server_url || ''} onChangeText={text => onChange?.('server_url', text)}
            palette={fieldPalette} />
          <Button label={uiText("Start device login")} busy={busy} onPress={onStartDevice} palette={buttons} />
          <Text style={[styles.hint, { color: colors.textMuted }]}>{uiText("This service uses a device-code login rather than a one-step form.")}</Text>
        </View> : <View style={styles.devicePanel}>
          <Text style={[styles.body, { color: colors.textSecondary }]}>{uiText("Enter this code on your server:")}</Text>
          <Text style={[styles.deviceCode, { color: colors.text, borderColor: colors.border }]}>{device.code}</Text>
          <Text selectable style={[styles.hint, { color: colors.textMuted }]}>{device.verificationUri}</Text>
          <Text style={[styles.body, { color: colors.warning }]}>{device.status || uiText('Waiting for approval…')}</Text>
          <EditorActions label={uiText("Check again")} cancelLabel={uiText("Open Import setup instead")}
            onSubmit={onCheckDevice} onCancel={onOpenImport} busy={busy} palette={{ ...colors, ...buttons }} />
        </View>}
      </View> : null}
    </View>
    <FormError message={error} palette={colors} />
    <Button label={uiText("Skip for now")} tone="surface" disabled={busy} onPress={onSkip} palette={buttons} />
  </View>;
}

export function OnboardingIntegrationStep({
  source,
  guide,
  copy = {},
  onCopy,
  onOpenLink,
  onSkip,
  onContinue,
  busy = false,
  palette,
  buttonPalette,
}) {
  const colors = resolveColors(palette);
  const buttons = resolveButtons(buttonPalette);
  return <View style={styles.section}>
    {/* The guide paints its own card, so this wrapper paints none (L-SURFACE). */}
    <View style={styles.setupIntro}>
      <SourceIdentity source={source} colors={colors} />
      <Text style={[styles.body, { color: colors.textSecondary }]}>
        {uiMessage("You imported %(value_1)s's history, but that only covers what already happened. Set up a webhook so new plays are tracked as they happen.", source?.name || uiText('this service'))}
      </Text>
      {guide ? <SetupGuide guide={guide} copy={copy} onCopy={onCopy} onOpenLink={onOpenLink}
        palette={colors} buttonPalette={buttons} /> : null}
    </View>
    <EditorActions label={uiText("I’ve added the webhook")} cancelLabel={uiText("Skip for now")}
      onSubmit={onContinue} onCancel={onSkip} busy={busy} palette={{ ...colors, ...buttons }} />
  </View>;
}

export function OnboardingImportStatusStep({
  sources = [],
  onContinue,
  onRefresh,
  refreshing = false,
  palette,
  buttonPalette,
}) {
  const colors = resolveColors(palette);
  const buttons = resolveButtons(buttonPalette);
  return <View style={styles.section}>
    <Text style={[styles.body, { color: colors.textSecondary }]}>{uiText("Your connected services are queued to import. This can take a few minutes depending on how much history they have.")}</Text>
    {sources.length ? <View style={styles.optionList}>
      {sources.map(item => <View key={item.source.slug} style={[styles.sourceRow, { borderColor: colors.border, backgroundColor: colors.surfaceStrong }]}>
        <SourceIdentity source={item.source} colors={colors} />
        <Chip label={runLabels[item.run?.status] || runLabels.queued} palette={toneChip(colors, runTone(item.run?.status))} />
        {item.run?.error ? <Text style={[styles.error, { color: colors.danger }]}>{item.run.error}</Text> : null}
      </View>)}
    </View> : <Text style={[styles.body, { color: colors.textMuted }]}>{uiText("No services connected yet. You can connect one anytime from Settings > Import.")}</Text>}
    <Button label={uiText("Refresh progress")} tone="surface" busy={refreshing} onPress={onRefresh} palette={buttons} />
    <EditorActions label={uiText("Continue")} onSubmit={onContinue} palette={{ ...colors, ...buttons }} />
  </View>;
}

export function OnboardingCompleteStep({
  mediaTypeCount = 0,
  connectedSources = [],
  onRestart,
  palette,
  buttonPalette,
}) {
  const colors = resolveColors(palette);
  const buttons = resolveButtons(buttonPalette);
  return <View style={styles.section}>
    <Text style={[styles.body, { color: colors.textSecondary }]}>{uiText("Your setup is saved. You can change media types, services and metadata keys anytime in Settings.")}</Text>
    <View style={[styles.summaryPanel, { borderColor: colors.border, backgroundColor: colors.surfaceStrong }]}>
      <Text style={[styles.summaryLine, { color: colors.text }]}>
        {uiMessage("Media types tracked: %(value_1)s", mediaTypeCount)}
      </Text>
      <Text style={[styles.summaryLine, { color: colors.text }]}>
        {uiMessage("Connected services: %(value_1)s", connectedSources.length)}
      </Text>
    </View>
    {connectedSources.length ? <View style={styles.optionList}>
      {connectedSources.map(source => <View key={source.slug} style={[styles.sourceRow, { borderColor: colors.border, backgroundColor: colors.surfaceStrong }]}>
        <SourceIdentity source={source} colors={colors} />
        <Chip label={uiText("Connected")} palette={toneChip(colors, 'success')} />
      </View>)}
    </View> : null}
    <Button label={uiText("Run guided setup again")} tone="surface" onPress={onRestart} palette={buttons} />
  </View>;
}

const styles = StyleSheet.create({
  stack: { gap: 12, minWidth: 0 },
  progressHeader: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
  progressChips: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 4, flexShrink: 1 },
  progressItem: { flexDirection: 'row', alignItems: 'center', gap: 4 },
  progressArrow: { fontSize: 12 },
  notice: { borderWidth: 1, borderRadius: 8, padding: 10, gap: 2 },
  noticeTitle: { fontSize: 13, fontWeight: '700' },
  noticeCopy: { fontSize: 12, lineHeight: 17 },
  explanation: { gap: 6 },
  body: { fontSize: 13, lineHeight: 19 },
  meta: { fontSize: 12 },
  hint: { fontSize: 12, lineHeight: 17 },
  error: { fontSize: 12, lineHeight: 17 },
  section: { gap: 12, minWidth: 0 },
  optionList: { gap: 8 },
  footer: { borderTopWidth: 1, paddingTop: 12 },
  fields: { gap: 8, minWidth: 0 },
  textLink: { alignSelf: 'flex-start', paddingVertical: 2 },
  linkText: { fontSize: 12, fontWeight: '600', textDecorationLine: 'underline' },
  sourceRow: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 8, borderWidth: 1, borderRadius: 8, padding: 10 },
  sourceIdentity: { flexDirection: 'row', alignItems: 'center', gap: 8, flexShrink: 1, minWidth: 0 },
  avatar: { alignItems: 'center', justifyContent: 'center', width: 26, height: 26, borderRadius: 13, borderWidth: 1 },
  avatarText: { fontSize: 12, fontWeight: '700' },
  sourceCopy: { flexShrink: 1, gap: 1, minWidth: 0 },
  sourceName: { fontSize: 14, fontWeight: '600' },
  sourceDescription: { fontSize: 12, lineHeight: 17 },
  setupPanel: { borderWidth: 1, borderRadius: 8, padding: 12, gap: 10 },
  setupIntro: { gap: 10 },
  devicePanel: { gap: 8, alignItems: 'flex-start' },
  deviceCode: { borderWidth: 1, borderRadius: 6, paddingHorizontal: 10, paddingVertical: 6, fontSize: 18, fontWeight: '700', letterSpacing: 2 },
  summaryPanel: { borderWidth: 1, borderRadius: 8, padding: 12, gap: 4 },
  summaryLine: { fontSize: 14, fontWeight: '600' },
});
