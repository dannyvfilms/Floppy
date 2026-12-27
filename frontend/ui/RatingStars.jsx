import React, { useState } from 'react';
import { Pressable, Text, View } from 'react-native';
import { useRatingDecimals } from './ratingPrecision';
import { starFill, starPick } from './ratingSessionModel';

/**
 * Shared star row for every rating popup. Presentation and hover/selection only:
 * the surface adapter owns the write, the CSRF token and any popup state.
 * A star picks whole stars. With the viewer's "decimals" preset (or an explicit `step`)
 * the position inside the star picks part of it (hover previews the same on the web).
 * Selecting the current value again clears it (`onSelect(null)`). A part-filled star is
 * the lit star clipped over the unlit one, so `renderStar(lit)` callers need no change.
 */
export function RatingStars({ scaleMax, value, label, renderStar, onSelect, palette, showLabels = true, step }) {
  const decimals = useRatingDecimals();
  const unit = step || (decimals ? 0.1 : 0.5);
  const [hover, setHover] = useState(null);
  const [widths, setWidths] = useState({});
  const shown = hover ?? value;
  const has = shown !== null && shown !== undefined;
  // Where in the star the pointer is: web reads the DOM box, native uses the touch's local x.
  // A keyboard press has no position and picks the whole star.
  const pick = (star, event) => {
    const native = event?.nativeEvent ?? event;
    const box = event?.currentTarget?.getBoundingClientRect?.();
    const clientX = native?.clientX ?? native?.pageX;
    if (box && typeof clientX === 'number') return starPick(star, (clientX - box.left) / box.width, unit);
    return starPick(star, native?.locationX / widths[star], unit);
  };
  const hoverAt = (star, event) => setHover(pick(star, event));
  return <View role="group" accessibilityLabel={label}
    style={{ flexDirection: 'row', justifyContent: 'space-between', marginBottom: 4 }}
    onPointerLeave={() => setHover(null)}>
    {Array.from({ length: scaleMax }, (_, index) => {
      const star = index + 1;
      const fill = has ? starFill(star, shown) : 0;
      const lit = fill >= 1;
      const part = fill > 0 && !lit;
      const width = widths[star];
      return <Pressable key={star} role="button" accessibilityLabel={`${label} ${star}/${scaleMax}`}
        aria-pressed={value !== null && value !== undefined && Math.ceil(value) === star}
        onPress={event => { const next = hover !== null && Math.ceil(hover) === star ? hover : pick(star, event); onSelect(value === next ? null : next); }}
        onHoverIn={event => hoverAt(star, event)}
        onPointerMove={event => hoverAt(star, event)}
        style={({ focused }) => [{ alignItems: 'center' }, focused && palette.focusStyle]}>
        <View onLayout={event => setWidths(current => (current[star] === event.nativeEvent.layout.width
          ? current : { ...current, [star]: event.nativeEvent.layout.width }))}
        style={{ color: lit ? palette.lit : palette.unlit }}>
          {part && width ? <View>
            {renderStar(false)}
            <View style={{ position: 'absolute', left: 0, top: 0, bottom: 0, width: width * fill, overflow: 'hidden' }}>
              <View style={{ width, color: palette.lit }}>{renderStar(true)}</View>
            </View>
          </View> : renderStar(lit)}
        </View>
        {showLabels ? <Text style={{ fontSize: 12, marginTop: 4, color: palette.muted }}>{star}</Text> : null}
      </Pressable>;
    })}
  </View>;
}
