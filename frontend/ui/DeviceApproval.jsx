import { uiText } from './uiText';
import React, { useState } from 'react';
import { StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { Button } from './Button';
import { EditorActions } from './MediaCardFormControls';
import { TextField } from './TextField';
import { themePalette } from './themePalette';

const DEFAULT_PALETTE = themePalette([
  'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'text', 'textSecondary', 'textMuted',
  'accentContrast:onAccentStrong',
], {
  accent: '#4f46e5',
  dangerTint: 'rgba(239, 68, 68, 0.1)',
  dangerBorder: 'rgba(239, 68, 68, 0.4)',
  successTint: 'rgba(74, 222, 128, 0.1)',
  successBorder: 'rgba(74, 222, 128, 0.28)',
  warningTint: 'rgba(245, 158, 11, 0.1)',
  warningBorder: 'rgba(245, 158, 11, 0.4)',
  mono: 'Courier',
  focusStyle: {},
});

function Notice({ tone, colors, children }) {
  return <View style={[styles.notice, { backgroundColor: colors[`${tone}Tint`], borderColor: colors[`${tone}Border`] }]}>
    {children}
  </View>;
}

/**
 * Presentation for the OAuth device approval page. The caller owns the posting:
 * `onContinue(code)` looks a code up, `onDecide('approve' | 'deny')` answers it.
 * `authorization` is { state: 'approved' | 'denied' | 'pending', clientName,
 * fullAccount, scopes: [{ label, description }] } or null.
 */
export function DeviceApprovalCard({
  userCode = '',
  error = '',
  success = '',
  authorization = null,
  busy = false,
  palette = {},
  onContinue,
  onDecide,
}) {
  const colors = { ...DEFAULT_PALETTE, ...palette };
  const [code, setCode] = useState(userCode);
  const stacked = useWindowDimensions().width < 640;
  const pending = authorization && !error && !success;
  const deciding = pending && authorization.state === 'pending';
  const submitCode = () => {
    if (!busy && code.trim()) onContinue?.(code.trim());
  };
  return <View style={styles.page}>
    <View>
      <Text accessibilityRole="header" style={[styles.title, { color: colors.text }]}>{uiText("Authorise Application")}</Text>
      <Text style={[styles.lede, { color: colors.textMuted }]}>{uiText('Enter the code shown on your device, then review the permissions before allowing access.')}</Text>
    </View>

    <View style={[styles.card, { backgroundColor: colors.surface }]}>
      <View style={styles.codeBlock}>
        <Text style={[styles.label, { color: colors.text }]}>{uiText("Device code")}</Text>
        <View style={[styles.codeRow, stacked ? styles.stacked : styles.inline]}>
          <TextField
            labelHidden
            accessibilityLabel={uiText('Device code')}
            autoComplete="one-time-code"
            inputProps={{ autoCapitalize: 'characters', spellCheck: false }}
            disabled={busy}
            onChangeText={setCode}
            onSubmitEditing={submitCode}
            placeholder={uiText('ABCD-EFGH')}
            value={code}
            palette={{ ...colors, inputBackground: colors.surfaceStrong, textSecondary: colors.text }}
            fieldStyle={!stacked && styles.inputGrow}
            inputStyle={[styles.input, { fontFamily: colors.mono }]}
          />
          <Button label={uiText('Continue')} tone={deciding ? 'surface' : 'primary'} size="base"
            onPress={submitCode} disabled={busy || !code.trim()} width={stacked ? 'full' : 'auto'} />
        </View>
      </View>

      {error ? <Notice tone="danger" colors={colors}>
        <Text accessibilityRole="alert" style={[styles.noticeText, { color: colors.text }]}>{error}</Text>
      </Notice> : null}

      {success ? <Notice tone="success" colors={colors}>
        <Text style={[styles.noticeText, { color: colors.text }]}>{success} {uiText("You can return to your device.")}</Text>
      </Notice> : null}

      {pending && authorization.state === 'approved' ? <Notice tone="success" colors={colors}>
        <Text style={[styles.noticeText, { color: colors.text }]}>{uiText("This application has already been authorised. You can return to your device.")}</Text>
      </Notice> : null}

      {pending && authorization.state === 'denied' ? <View style={[styles.notice, { backgroundColor: colors.surfaceMuted, borderColor: colors.border }]}>
        <Text style={[styles.noticeText, { color: colors.text }]}>{uiText("This application request has already been denied.")}</Text>
      </View> : null}

      {deciding ? <View style={[styles.decision, { borderTopColor: colors.border }]}>
        <View>
          <Text style={[styles.small, { color: colors.textMuted }]}>{uiText("Application")}</Text>
          <Text style={[styles.client, { color: colors.text }]}>{authorization.clientName}</Text>
        </View>

        {authorization.fullAccount ? <Notice tone="warning" colors={colors}>
          <Text style={[styles.noticeText, { color: colors.text }]}>
            <Text style={styles.bold}>{uiText("Approving signs the Floppy app into your account with full access.")}</Text>
            {' '}{uiText('It can do everything you can do when signed in, including changing your account, connections and tokens.')}</Text>
          <Text style={[styles.noticeText, styles.noticeGap, { color: colors.text }]}>{uiText("Only approve if you started this sign-in from the Floppy app yourself.")}</Text>
        </Notice> : <>
          <Notice tone="warning" colors={colors}>
            <Text style={[styles.noticeText, { color: colors.text }]}>
              <Text style={styles.bold}>{uiText("Unverified application.")}</Text>
              {' '}{uiText('Floppy cannot check who made it. The name above is whatever the app chose for itself.')}</Text>
          </Notice>
          <View>
            <Text accessibilityRole="header" style={[styles.permissions, { color: colors.text }]}>{uiText("Requested permissions")}</Text>
            <View style={styles.scopeList}>
              {(authorization.scopes || []).map(item => <View key={item.label} style={[styles.scope, { backgroundColor: colors.surfaceStrong }]}>
                <Text style={[styles.scopeLabel, { color: colors.text }]}>{item.label}</Text>
                <Text style={[styles.scopeText, { color: colors.textMuted }]}>{item.description}</Text>
              </View>)}
            </View>
          </View>
        </>}

        <EditorActions label={uiText('Allow')} cancelLabel={uiText('Deny')} busy={busy} palette={colors}
          onSubmit={() => onDecide?.('approve')} onCancel={() => onDecide?.('deny')} />
      </View> : null}
    </View>

    <Text style={[styles.footer, { color: colors.textMuted }]}>{uiText('Only approve a code you requested from a device or application you recognise. Floppy never gives the application your password.')}</Text>
  </View>;
}

const styles = StyleSheet.create({
  page: { width: '100%', maxWidth: 672, alignSelf: 'center', gap: 24 },
  title: { fontSize: 30, lineHeight: 36, fontWeight: '700' },
  lede: { fontSize: 14, lineHeight: 20, marginTop: 8 },
  card: { borderRadius: 8, padding: 24, gap: 24 },
  codeBlock: { gap: 12 },
  label: { fontSize: 14, lineHeight: 20, fontWeight: '500' },
  codeRow: { gap: 12 },
  stacked: { flexDirection: 'column' },
  inline: { flexDirection: 'row', alignItems: 'center' },
  input: { paddingVertical: 8, fontSize: 16, lineHeight: 24, letterSpacing: 0.8, textTransform: 'uppercase' },
  inputGrow: { flex: 1, minWidth: 0 },
  notice: { borderWidth: 1, borderRadius: 6, paddingHorizontal: 16, paddingVertical: 12 },
  noticeText: { fontSize: 14, lineHeight: 20 },
  noticeGap: { marginTop: 8 },
  bold: { fontWeight: '700' },
  decision: { borderTopWidth: 1, paddingTop: 24, gap: 16 },
  small: { fontSize: 14, lineHeight: 20 },
  client: { fontSize: 20, lineHeight: 28, fontWeight: '600', marginTop: 4 },
  permissions: { fontSize: 16, lineHeight: 24, fontWeight: '500', marginBottom: 12 },
  scopeList: { gap: 12 },
  scope: { borderRadius: 6, padding: 12 },
  scopeLabel: { fontSize: 14, lineHeight: 20, fontWeight: '500' },
  scopeText: { fontSize: 12, lineHeight: 16, marginTop: 4 },
  footer: { fontSize: 12, lineHeight: 16 },
});
