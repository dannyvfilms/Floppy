import React from 'react';
import { Icon } from './Icon';
import { Spinner } from './Spinner';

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
  palette,
  icon,
  expanded,
  iconOnly = false,
  paddingX,
  ...props
}) {
  const shared = width !== undefined || size !== undefined || onPress !== undefined || busy;
  const className = buttonClasses({
    tone,
    small: shared ? size !== 'base' && size !== 'lg' : small,
    auto: shared ? width !== 'full' : auto,
    flat,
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
      // The button owns its corner (F-SHAPE); a screen's palette only rounds an icon-only control into a circle.
      ...(iconOnly ? (palette?.radius ? { borderRadius: palette.radius } : {}) : { borderRadius: 'var(--button-radius, 6px)' }),
      ...(paddingX === undefined ? {} : { paddingInline: paddingX }),
      // A surface tone object fills the button with its own colour, as on native.
      ...(tone === 'surface' && palette?.surface?.background
        ? { background: palette.surface.background, borderColor: palette.surface.border, color: palette.surface.text } : {}),
      // A palette's own ghost tokens win over the stylesheet's bordered ghost, as they do on native.
      ...(tone === 'ghost' && palette?.ghost?.border ? { borderColor: palette.ghost.border } : {}),
      ...(tone === 'ghost' && palette?.ghost?.text ? { color: palette.ghost.text } : {}),
    }
    : undefined;
  const common = {
    className: classes,
    style: sharedStyle,
    'aria-label': accessibilityLabel || (busy && typeof content === 'string' ? content : undefined),
    'aria-busy': busy || undefined,
    'aria-expanded': expanded,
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
