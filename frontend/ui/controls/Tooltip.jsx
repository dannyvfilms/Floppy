import { uiText } from '../uiText';
import { ModalPopover } from '../Modal';
import { IconButton } from '../IconButton';
import { actionIcons } from '../actionIcons';
import { infoIconSize } from '../infoIconSize';
import { inlineTrigger } from './inlineTrigger';
import React, { useEffect, useRef, useState } from 'react';
import { Pressable, StyleSheet, Text, useWindowDimensions, View } from 'react-native';

// Legacy visual intent: a small muted info trigger and a compact help bubble.
const FALLBACK_PALETTE = {
  triggerBackground: 'transparent',
  triggerHoverBackground: 'rgba(161, 161, 170, 0.16)',
  triggerText: '#a1a1aa',
  bubbleBackground: '#3f3f46',
  bubbleBorder: '#3f3f46',
  bubbleText: '#fafafa',
  bubbleWidth: 240,
  bubbleRadius: 10,
  fontSize: 14,
  overlay: 'transparent',
  focusStyle: {},
};

const PLACEMENTS = new Set(['top', 'bottom', 'left', 'right']);
const VIEWPORT_MARGIN = 8;
const ANCHOR_GAP = 10;
// A rotated square whose two outer edges make the pointer.
const ARROW = 10;
// The smallest web target. The hit slop brings native to 48.
const TARGET = 24;
const HIT_SLOP = 12;

function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

/**
 * Accessible help trigger with a native popover bubble.
 *
 * The legacy contract is `Tooltip({ label, text })`. Callers may also control
 * visibility with `open`/`onOpenChange`, choose a `placement` or supply a palette.
 * `textSize` is the font size of the text beside the trigger.
 * `inline` places the trigger inside a `<Text>`, after its last word (F-ICON.4).
 */
export function Tooltip({
  label,
  text,
  open,
  onOpenChange,
  placement = 'top',
  palette,
  textSize = 16,
  closeLabel = uiText('Close'),
  inline = false,
}) {
  const viewport = useWindowDimensions();
  const [internalOpen, setInternalOpen] = useState(false);
  const [anchor, setAnchor] = useState(null);
  const [size, setSize] = useState(null);
  const triggerRef = useRef(null);
  const isControlled = open !== undefined;
  const visible = isControlled ? Boolean(open) : internalOpen;
  const colors = { ...FALLBACK_PALETTE, ...(palette || {}) };
  // The icon follows the theme's text colour: the fixed gray vanished on light.
  if (palette?.textSecondary && !palette.triggerText) colors.triggerText = palette.textSecondary;
  const fontSize = colors.fontSize ?? 12;
  const side = PLACEMENTS.has(placement) ? placement : 'top';
  const content = text ?? label ?? '';
  const iconSize = infoIconSize(textSize);

  function changeOpen(next) {
    if (!isControlled) {
      setInternalOpen(next);
    }
    onOpenChange?.(next);
  }

  function close() {
    changeOpen(false);
  }

  function measureTrigger() {
    const node = triggerRef.current;
    if (!node || typeof node.measureInWindow !== 'function') {
      return;
    }
    node.measureInWindow((x, y, width, height) => {
      setAnchor({ x, y, width, height });
    });
  }

  useEffect(() => {
    if (visible) {
      measureTrigger();
    } else {
      setAnchor(null);
      setSize(null);
    }
  }, [visible]);

  const maxWidth = Math.min(
    colors.bubbleWidth ?? 240,
    Math.max(0, viewport.width - VIEWPORT_MARGIN * 2),
  );
  // The bubble hugs its text, so it is placed from its measured size.
  const bubbleWidth = size?.width ?? maxWidth;
  const height = size?.height ?? 40;
  let left;
  let top;

  if (anchor) {
    if (side === 'left' || side === 'right') {
      top = anchor.y + anchor.height / 2 - height / 2;
      left = side === 'left'
        ? anchor.x - bubbleWidth - ANCHOR_GAP
        : anchor.x + anchor.width + ANCHOR_GAP;
      if (side === 'left' && left < VIEWPORT_MARGIN) {
        left = anchor.x + anchor.width + ANCHOR_GAP;
      }
      if (side === 'right' && left + bubbleWidth > viewport.width - VIEWPORT_MARGIN) {
        left = anchor.x - bubbleWidth - ANCHOR_GAP;
      }
    } else {
      left = anchor.x + anchor.width / 2 - bubbleWidth / 2;
      top = side === 'bottom'
        ? anchor.y + anchor.height + ANCHOR_GAP
        : anchor.y - height - ANCHOR_GAP;
      if (side === 'top' && top < VIEWPORT_MARGIN) {
        top = anchor.y + anchor.height + ANCHOR_GAP;
      }
      if (side === 'bottom' && top + height > viewport.height - VIEWPORT_MARGIN) {
        top = anchor.y - height - ANCHOR_GAP;
      }
    }
  } else {
    left = (viewport.width - bubbleWidth) / 2;
    top = (viewport.height - height) / 2;
  }

  left = clamp(left, VIEWPORT_MARGIN, Math.max(VIEWPORT_MARGIN, viewport.width - bubbleWidth - VIEWPORT_MARGIN));
  top = clamp(top, VIEWPORT_MARGIN, Math.max(VIEWPORT_MARGIN, viewport.height - height - VIEWPORT_MARGIN));
  const vertical = side === 'top' || side === 'bottom';
  const below = anchor ? top > anchor.y : side === 'bottom';
  const arrowLeft = anchor
    ? clamp(anchor.x + anchor.width / 2 - left - ARROW / 2 - 1, colors.bubbleRadius,
      Math.max(colors.bubbleRadius, bubbleWidth - colors.bubbleRadius - ARROW - 2))
    : 0;

  return <View ref={triggerRef} collapsable={false} style={inline ? styles.inline : styles.root}>
    {/* The target is bigger than the icon, so the margin pulls it back in: the row is laid out around the icon. */}
    <IconButton icon={actionIcons.info} iconSize={iconSize} size={TARGET} hitSlop={HIT_SLOP}
      label={label || (typeof content === 'string' ? content : undefined)} expanded={visible}
      palette={{ text: colors.triggerText, surface: colors.triggerBackground,
        surfaceHover: colors.triggerHoverBackground, focusStyle: colors.focusStyle }}
      style={{ margin: (iconSize - TARGET) / 2 }} onPress={() => changeOpen(!visible)} />
    <ModalPopover open={visible} onClose={close} overlayColor={colors.overlay}>
      <View
        role="tooltip"
        onLayout={event => {
          const { width, height: next } = event.nativeEvent.layout;
          if (!size || Math.abs(width - size.width) > 0.5 || Math.abs(next - size.height) > 0.5) {
            setSize({ width, height: next });
          }
        }}
        style={[styles.bubble, {
          // Measured at the left edge and unseen, so the screen edge cannot squeeze it.
          left: size ? left : VIEWPORT_MARGIN,
          top,
          opacity: size ? 1 : 0,
          maxWidth,
          backgroundColor: colors.bubbleBackground,
          borderColor: colors.bubbleBorder,
          borderRadius: colors.bubbleRadius,
        }]}>
        {anchor && vertical ? <View style={[styles.arrow, below ? styles.arrowUp : styles.arrowDown, {
          left: arrowLeft,
          backgroundColor: colors.bubbleBackground,
          borderColor: colors.bubbleBorder,
        }]} /> : null}
        {/* Pressing the bubble closes it, as do an outside press and Escape: no close button to line up. */}
        <Pressable accessibilityRole="button" accessibilityLabel={typeof content === 'string' ? content : label}
          accessibilityHint={closeLabel} onPress={close} onAccessibilityEscape={close} style={styles.bubbleBody}>
          <Text accessibilityLiveRegion="polite" style={{
            color: colors.bubbleText,
            fontSize,
            lineHeight: Math.round(fontSize * 1.4),
          }}>{content}</Text>
        </Pressable>
      </View>
    </ModalPopover>
  </View>;
}

const styles = StyleSheet.create({
  // Centred on the text beside it, also in a row that lines its text up on the baseline.
  root: { alignSelf: 'center' },
  inline: inlineTrigger,
  bubble: {
    position: 'absolute',
    borderWidth: 1,
    shadowColor: '#000',
    shadowOpacity: 0.22,
    shadowRadius: 10,
    shadowOffset: { width: 0, height: 6 },
    elevation: 8,
  },
  bubbleBody: { paddingHorizontal: 14, paddingVertical: 10 },
  arrow: { position: 'absolute', width: ARROW, height: ARROW, transform: [{ rotate: '45deg' }] },
  arrowUp: { top: -ARROW / 2 - 1, borderTopWidth: 1, borderLeftWidth: 1 },
  arrowDown: { bottom: -ARROW / 2 - 1, borderBottomWidth: 1, borderRightWidth: 1 },
});
