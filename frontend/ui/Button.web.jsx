import React from 'react';
import { Button as SharedButton } from './Button.jsx';
import { Icon } from './Icon';
import { Spinner } from './Spinner';

// Top alignment keeps an icon or spinner from stretching the line, and so the button.
const contentRow = { display: 'inline-flex', alignItems: 'center', gap: '0.375em', verticalAlign: 'top' };
const sizedContent = { ...contentRow, gridArea: '1 / 1', justifyContent: 'center' };
const sizingContent = { ...sizedContent, visibility: 'hidden' };
const pendingContent = { display: 'inline-grid', maxWidth: '100%', verticalAlign: 'top' };
const iconSlot = { display: 'inline-flex', fontSize: '1em', flexShrink: 0 };

function buttonClasses({ tone, size, small, auto, flat, danger, secondary }) {
  let classes = 'ui-button';
  if (flat) classes += ' ui-button-flat';
  if (danger) classes += ' ui-button-danger';
  if (secondary) classes += ' ui-button-secondary';
  if (tone) classes += ` ui-button-tone-${tone}`;
  if (small) classes += ' ui-button-small';
  if (size === 'sm' || size === 'lg') classes += ` ui-button-${size}`;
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
  busy: pending,
  pendingLabel,
  width,
  size,
  accessibilityLabel,
  icon,
  expanded,
  iconOnly = false,
  chip = false,
  paddingX,
  navigation = false,
  ...props
}) {
  if (navigation) {
    return <SharedButton navigation {...props} label={label} tone={tone} size={size} disabled={disabled}
      expanded={expanded} onPress={onPress}>{children}</SharedButton>;
  }
  const busy = Boolean(pending);
  const shared = width !== undefined || size !== undefined || onPress !== undefined;
  const autoWidth = shared ? width !== 'full' : auto;
  const className = buttonClasses({
    tone,
    size,
    small: !shared && small,
    auto: autoWidth,
    flat,
    danger,
    secondary,
  });
  const content = children ?? label;
  const classes = `${className}${iconOnly ? ' ui-button-icon-only' : ''}${chip ? ' ui-button-chip' : ''}`;
  const pendingText = typeof pendingLabel === 'string' ? pendingLabel : content;
  const spinnerSize = icon && !iconOnly ? '1em' : size === 'sm' ? 12 : 14;
  const spinner = <Spinner size={spinnerSize} color="currentColor" />;
  const glyph = icon ? <span style={iconSlot}><Icon spec={icon} /></span> : null;
  const shown = busy ? pendingText : content;
  const adornment = busy ? spinner : glyph;
  let body = adornment ? <span style={contentRow}>{adornment}{shown}</span> : shown;
  if (pending !== undefined && typeof content === 'string' && autoWidth && !iconOnly) {
    // Both labels contribute to the grid's intrinsic width. Only the active
    // label is painted or announced, and the hidden state never animates.
    const hiddenWidth = busy ? (icon ? '1em' : undefined) : spinnerSize;
    body = <span style={pendingContent}>
      <span style={sizedContent}>{adornment}{shown}</span>
      <span aria-hidden="true" style={sizingContent}>
        {hiddenWidth ? <span style={{ width: hiddenWidth, flexShrink: 0 }} /> : null}
        {busy ? content : pendingText}
      </span>
    </span>;
  }
  const onClick = onPress || props.onClick;
  const { onClick: _legacyClick, ...rest } = props;
  const common = {
    className: classes,
    style: paddingX === undefined ? undefined : { paddingInline: paddingX },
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
