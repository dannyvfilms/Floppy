import React from 'react';
import { Button as SharedButton } from './Button.jsx';
import { Icon } from './Icon';
import { Spinner } from './Spinner';

const disclosure = 'font-medium text-[var(--color-link)] hover:text-[var(--color-link-hover)] transition-colors cursor-pointer';
const webPresentations = {
  inlineLink: `inline whitespace-nowrap align-baseline ml-1 text-[13px] ${disclosure}`,
  compactLink: `mt-2 inline-flex text-[13px] ${disclosure}`,
  blockLink: `mt-2 inline-flex text-sm ${disclosure}`,
  toolbarLink: 'ui-bulk-deselect',
  status: 'media-quick-status-button',
  grip: 'sidebar-drag-handle cursor-grab touch-none mr-2 text-[var(--color-text-muted)] hover:text-[var(--color-text-secondary)]',
  eye: 'p-2 bg-indigo-600 hover:bg-indigo-700 text-white rounded-full transition duration-300 cursor-pointer',
  eyeClosed: 'p-2 bg-gray-600 hover:bg-gray-500 text-white rounded-full transition duration-300 cursor-pointer',
};

function buttonClasses({ tone, small, auto, flat, danger, secondary }) {
  let classes = 'ui-button';
  if (flat) classes += ' ui-button-flat';
  if (danger) classes += ' ui-button-danger';
  if (secondary) classes += ' ui-button-secondary';
  if (tone) classes += ` ui-button-tone-${tone}`;
  if (small) classes += ' ui-button-small';
  if (auto) classes += ' ui-button-auto';
  return classes;
}

/** Browser implementation for both the legacy button tag and the shared
 * React Native Button contract. Form, link and htmx props stay on the native
 * element; the shared `onPress`, busy and auto-width props map to it.
 */
export function Button({
  label,
  children,
  tone,
  small = false,
  auto = false,
  flat = false,
  presentation,
  danger = false,
  secondary = false,
  href,
  disabled = false,
  type = 'button',
  attrs = {},
  onPress,
  busy = false,
  pendingLabel,
  width,
  size,
  accessibilityLabel,
  accessibilityHint,
  buttonRef,
  palette,
  icon,
  expanded,
  selected,
  selectTrigger,
  iconOnly = false,
  ...props
}) {
  // SelectField measures its trigger in window coordinates on all platforms.
  // Keep the RNW ref and field layout, including the compact grouped variant.
  if (selectTrigger) return <SharedButton {...{ buttonRef, selectTrigger, palette, disabled, busy, onPress,
    expanded, accessibilityLabel, accessibilityHint }}>{children}</SharedButton>;
  const shared = width !== undefined || size !== undefined || onPress !== undefined || busy;
  const className = webPresentations[presentation] || buttonClasses({
    tone,
    small: shared ? size !== 'base' && size !== 'lg' : small,
    auto: shared ? width !== 'full' : auto,
    flat: flat || presentation === 'form',
    danger,
    secondary,
  });
  const content = children ?? label;
  const classes = iconOnly ? `${className} ui-button-icon-only` : className;
  // Pending keeps the resting label (or an explicit pending label) beside a
  // spinner; the accessible name below stays the resting label.
  const shown = busy && typeof pendingLabel === 'string' ? pendingLabel : content;
  const spinnerColor = ['primary', 'danger-solid', 'danger-deep'].includes(tone) ? '#ffffff' : 'currentColor';
  const body = busy ? <span style={{ display: 'inline-flex', alignItems: 'center', gap: '0.375em' }}>
    <Spinner size={size === 'sm' ? 12 : 14} color={spinnerColor} />
    {shown}
  </span> : icon ? <span style={{ display: 'inline-flex', alignItems: 'center', gap: '0.375em' }}>
    <span style={{ display: 'inline-flex', fontSize: '1em' }}><Icon spec={icon} /></span>
    {shown}
  </span> : shown;
  const onClick = onPress || props.onClick;
  const { onClick: _legacyClick, ...rest } = props;
  const sharedStyle = shared
    ? {
      // Mirror the native editor scale while retaining the browser theme and focus ring.
      ...(size === 'lg' ? { minHeight: 48, fontSize: '1rem', lineHeight: 1.5, padding: '0.625rem 1rem' } : {}),
      ...(tone === 'surface' && !iconOnly ? { borderColor: 'var(--color-surface-border)' } : {}),
      ...(tone === 'ghost' && iconOnly ? { borderColor: 'transparent' } : {}),
      ...(palette?.radius ? { borderRadius: palette.radius } : {}),
      // A palette's own ghost tokens win over the stylesheet's bordered ghost, as they do on native.
      ...(tone === 'ghost' && palette?.ghost?.border ? { borderColor: palette.ghost.border } : {}),
      ...(tone === 'ghost' && palette?.ghost?.text ? { color: palette.ghost.text } : {}),
    }
    : undefined;
  const common = {
    ref: buttonRef,
    className: classes,
    style: sharedStyle,
    'aria-label': accessibilityLabel || (busy && typeof content === 'string' ? content : undefined),
    'aria-busy': busy || undefined,
    'aria-expanded': expanded,
    'aria-pressed': selected,
    role: selected === undefined ? undefined : 'button',
    'aria-description': accessibilityHint,
    onClick,
    ...attrs,
    ...rest,
  };
  // The spinner is visual feedback. Keep the full name available to screen readers.
  if (busy) {
    common['aria-busy'] = true;
    common['aria-label'] ??= typeof content === 'string' ? content : label;
  }
  const blocked = disabled || busy || common.disabled;
  if (href && blocked) {
    // Anchors have no disabled attribute. Withhold navigation and action
    // attributes while retaining the link's role and accessible name.
    return <a role="link" aria-disabled="true" aria-busy={common['aria-busy']}
      aria-label={common['aria-label']} className={common.className} style={common.style}>{body}</a>;
  }
  if (href) return <a href={href} {...common}>{body}</a>;
  return <button type={type} {...common} disabled={blocked} onClick={blocked ? undefined : common.onClick}>{body}</button>;
}
