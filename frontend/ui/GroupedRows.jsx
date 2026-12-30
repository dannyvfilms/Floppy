import { uiMessage, uiText } from './uiText';
import React, { createContext, useContext, useRef, useState } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Switch, Text, TextInput, View } from 'react-native';
import { actionIcons } from './actionIcons';
import { denseItemSize, textRoles } from './textRoles';
import { infoIconSize } from './infoIconSize';
import { DropdownItem, DropdownMenu } from './DropdownMenu';
import { IconButton } from './IconButton';
import { Icon } from './Icon';
import { ProviderLogo } from './ProviderLogo';
import { SelectField } from './SelectField';
import { systemSeparatorColor } from './separatorColor';
import { groupedVariant } from './groupedVariant';
import { themePalette } from './themePalette';

// Module constant: the platform never changes, and rows take no variant of their own.
const ANDROID = groupedVariant() === 'android';

const DEFAULT_PALETTE = themePalette([
  'text', 'textSecondary', 'textMuted', 'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'accent',
  'accentStrong', 'accentContrast:onAccentStrong', 'danger', 'success', 'warning',
], {
  radius: 10,
  radiusSmall: 6,
  overlay: 'rgba(9, 9, 11, 0.72)',
  focusStyle: {},
});

export function groupPalette(palette) {
  return { ...DEFAULT_PALETTE, ...(palette || {}) };
}

export const SWATCHES = ['#3486e8', '#df5b26', '#1c9e76', '#d99700', '#999792'];

// C-ROW.8: in a desktop editor the labels of a group share one narrow column and every value starts right
// beside it. `RowGroup labelWidth` sets it for all its rows; without it rows keep their trailing values.
const LabelColumnContext = createContext(0);
export const useLabelColumn = () => useContext(LabelColumnContext);

// L-COLUMNS: two related groups side by side while each keeps a readable width, stacked in the same order
// when it cannot. The groups wrap by their own measured room, so no caller asks for the window width.
export function GroupColumns({ children, minWidth = 288 }) {
  return <View style={styles.groupColumns}>
    {React.Children.toArray(children).filter(Boolean).map((group, index) =>
      <View key={group.key ?? index} style={[styles.groupColumn, { flexBasis: minWidth }]}>{group}</View>)}
  </View>;
}

// One line of the Collection Summary's breakdown: optional colour swatch, name, optional count.
// The Summary card and the expandable rows (Platform, Genre) both draw it.
export function BreakdownRow({ label, count, value, swatch, icon, onPress, palette: suppliedPalette, accessibilityLabel, accessibilityRole = 'link', testID }) {
  const palette = groupPalette(suppliedPalette);
  const row = <View style={styles.contextRow}>
    {icon ? <Icon spec={actionIcons[icon]} size={15} color={swatch || palette.link} />
      : swatch ? <View style={[styles.contextSwatch, { backgroundColor: swatch }]} /> : null}
    <Text style={[styles.contextRowLabel, { color: onPress ? palette.accent : palette.text }]}>{label}</Text>
    {count > 0 || value ? <Text style={[styles.contextMeta, { color: palette.textMuted }]}>{value || count}</Text> : null}
    {onPress ? <Icon spec={actionIcons.chevronRight} size={14} color={palette.textMuted} /> : null}
  </View>;
  return onPress ? <Pressable testID={testID} accessibilityRole={accessibilityRole} accessibilityLabel={accessibilityLabel || label} onPress={onPress}>{row}</Pressable> : row;
}

export function GroupHeading({ title, palette: suppliedPalette, variant, level }) {
  const palette = groupPalette(suppliedPalette);
  const resolved = groupedVariant(variant);
  return <Text role={level ? 'heading' : undefined} aria-level={level}
    style={[styles.contextLabel, resolved === 'web' && styles.contextLabelWeb,
    resolved === 'android' && textRoles.groupLabel,
    { color: resolved === 'android' ? palette.accent : palette.textMuted }]}>{title}</Text>;
}

export function GroupSection({ title, palette, variant, children }) {
  return <View style={styles.contextSection}>
    <GroupHeading title={title} palette={palette} variant={variant} />
    {children}
  </View>;
}

// Both collection cards use one surface; web retains its compact dialog treatment.
function CardSurface({ children, footer, palette, variant, padded = true, contentRef, flushY = false, fill = false }) {
  const resolved = groupedVariant(variant);
  return <View style={[styles.collectionSurface, padded && styles.collectionSurfacePadded,
    resolved === 'web' && styles.collectionSurfaceWeb,
    resolved === 'android' && styles.collectionSurfaceAndroid,
    fill && styles.collectionSurfaceFill,
    { backgroundColor: palette.surface, borderColor: palette.border }]}>
    <View ref={contentRef} style={padded ? styles.collectionSurfaceContent : resolved === 'web'
      ? [styles.entryGroupWebContent, flushY && styles.entryGroupFlushY, footer && { paddingBottom: 0 }] : undefined}>{children}</View>
    {footer}
  </View>;
}

// flushY: rows already carry their own 50 pt height, so web drops the card's top and bottom padding.
export function GroupSurface({ children, footer, contentRef, flushY = false, fill = false, palette: suppliedPalette, variant }) {
  return <CardSurface palette={groupPalette(suppliedPalette)} variant={variant} padded={false} contentRef={contentRef} footer={footer} flushY={flushY} fill={fill}>{children}</CardSurface>;
}

// The line between two rows of a group. RowGroup draws it; a list inside one group (reorderable rows) uses it too.
export function RowDivider({ palette: suppliedPalette, variant, inset = ANDROID ? -16 : 0 }) {
  const palette = groupPalette(suppliedPalette);
  return <View style={groupedVariant(variant) !== 'web'
    ? [separatorStyle(palette), { marginLeft: inset }, ANDROID && { marginRight: -16 }]
    : [styles.rowDivider, { backgroundColor: palette.textMuted, marginLeft: inset }]} />;
}

// Grouped-card rows shared by Calendar Links and the Add Copy form: one card per
// group, 50 pt rows with a leading icon + label and a trailing control, hairline dividers.
// Expo uses the rounded surface with a 16 pt side inset; web keeps the compact bordered surface.
// `accessory` (a status chip or link) sits beside the heading, `intro` under it and `note` under the card.
export function RowGroup({ title, accessory, intro, note, headingLevel = 4, testID = 'row-group', labelWidth = 0,
  palette: suppliedPalette, variant, children }) {
  const palette = groupPalette(suppliedPalette);
  const resolved = groupedVariant(variant);
  const rows = React.Children.toArray(children).filter(Boolean);
  // Dividers line up with the labels, so they only indent when the rows carry icons.
  // Android's run the full width of the card (C-ROW).
  const inset = ANDROID ? -16 : rows.some(row => row.props?.icon || row.props?.lock) ? 28 : 0;
  return <View style={styles.groupSection} testID={testID}>
    {title || accessory ? <View style={styles.headingLine}>
      <View style={styles.headingText}>
        {title ? <GroupHeading title={title} palette={palette} variant={variant} level={headingLevel} /> : null}
      </View>
      {accessory || null}
    </View> : null}
    {intro ? <GroupNote palette={palette}>{intro}</GroupNote> : null}
    {rows.length ? <GroupSurface palette={palette} variant={variant} flushY>
      <LabelColumnContext.Provider value={labelWidth}><View style={resolved !== 'web' && styles.groupRows}>
        {rows.map((row, index) => <View key={row.key ?? index}>
          {index ? <RowDivider palette={palette} variant={variant} inset={inset} /> : null}
          {row}
        </View>)}
      </View></LabelColumnContext.Provider>
    </GroupSurface> : null}
    {note ? <GroupNote palette={palette} variant={variant}>{note}</GroupNote> : null}
  </View>;
}

// Explanatory text is one line on a phone (C-ROW); approved longer text shows two, then More. The line
// length is estimated from the measured width, so it works the same on web and native.
export function Explanation({ style, moreColor, children, length = typeof children === 'string' ? children.length : 0, ...props }) {
  const [width, setWidth] = useState(0);
  const [open, setOpen] = useState(false);
  const long = length > 2 * ((width || 320) / 6.5);
  return <View style={styles.explanation} onLayout={event => setWidth(event.nativeEvent.layout.width)}>
    <Text {...props} numberOfLines={long && !open ? 2 : undefined} style={style}>{children}</Text>
    {long ? <Pressable accessibilityRole="button" aria-expanded={open} accessibilityState={{ expanded: open }}
      hitSlop={10} onPress={() => setOpen(value => !value)}>
      <Text style={[style, styles.explanationMore, { color: moreColor }]}>{open ? uiText('Less') : uiText('More')}</Text>
    </Pressable> : null}
  </View>;
}

// Explanatory text that belongs to a group but sits outside its card.
// `flush` drops the inset for a message that stands on the page instead of under a group.
export function GroupNote({ children, tone, variant, flush, palette: suppliedPalette }) {
  const palette = groupPalette(suppliedPalette);
  const color = tone === 'danger' ? palette.danger : tone === 'success' ? palette.success : palette.textMuted;
  const style = [styles.groupNote, !flush && groupedVariant(variant) !== 'web' && styles.groupNoteNative, { color }];
  // Messages (tone) are never cut off.
  if (tone) return <Text accessibilityRole={tone === 'danger' ? 'alert' : undefined}
    accessibilityLiveRegion="polite" style={style}>{children}</Text>;
  return <Explanation style={style} moreColor={palette.accent}>{children}</Explanation>;
}

// A row whose content is not a label and a value: prose, steps, a form control.
export function GroupBody({ children, style }) {
  return <View style={[styles.groupBody, style]}>{children}</View>;
}

// The grouped-list separator. iOS: a hairline (one device pixel) in the system `separator` colour, which
// follows light and dark by itself. Elsewhere it is the same colour spelled out (60,60,67 at 29% on light,
// 84,84,88 at 65% on dark, chosen from the card surface); Android draws it 1 dp thick. Native only;
// web keeps its divider.
export function separatorStyle(palette) {
  const height = ANDROID ? 1 : StyleSheet.hairlineWidth;
  const system = systemSeparatorColor();
  if (system) return { height, backgroundColor: system };
  const text = String(palette.surface || '');
  const hex = /^#([0-9a-f]{6})$/i.exec(text);
  if (!hex) return { height, backgroundColor: 'rgba(60, 60, 67, 0.29)' };
  const [red, green, blue] = [0, 2, 4].map(at => parseInt(hex[1].slice(at, at + 2), 16));
  const dark = (0.299 * red + 0.587 * green + 0.114 * blue) / 255 < 0.5;
  return { height, backgroundColor: dark ? 'rgba(84, 84, 88, 0.65)' : 'rgba(60, 60, 67, 0.29)' };
}

function RowLabel({ icon, iconHint, image, label, detail, palette, tone, after, link, lock, whole, singleLine }) {
  const labelWidth = useLabelColumn();
  const color = tone === 'accent' ? palette.accent : tone === 'danger' ? palette.danger : palette.text;
  const content = hovered => <>
    {lock ? <FieldLock {...lock} icon={icon} palette={palette} />
      : image ? <ProviderLogo source={image} style={styles.rowImage} />
      // A long value must never squeeze the icon out of its column.
      : icon ? <View style={styles.rowIcon}><Icon spec={icon} description={iconHint} color={tone === 'accent' ? palette.accent : tone === 'danger' ? palette.danger : palette.textMuted} size={20} /></View> : null}
    {detail ? <View style={styles.rowTitles}>
      <Text style={[styles.rowLabelText, { color }, hovered && styles.rowLabelHovered]}>{label}</Text>
      <Text style={[styles.rowDetail, { color: palette.textMuted }]}>{detail}</Text>
    </View> : <Text numberOfLines={singleLine ? 1 : undefined} style={[styles.rowLabelText, labelWidth && styles.columnText, { color: labelWidth && !tone ? palette.textMuted : color }, hovered && styles.rowLabelHovered]}>{label}</Text>}
    {after}
  </>;
  // `link` ({ label, onPress, ...anchor props }) makes the logo and title open something else.
  if (!link) return <View style={[styles.rowLabel, whole && styles.rowLabelWhole, labelWidth && { width: labelWidth, flexShrink: 0 }]}>{content(false)}</View>;
  const { label: linkLabel, ...props } = link;
  return <Pressable accessibilityRole="link" accessibilityLabel={linkLabel || label} hitSlop={8} {...props}>
    {({ hovered }) => <View style={styles.rowLabel}>{content(hovered)}</View>}
  </Pressable>;
}

// Label on the left, any control or value on the right; a value + onPress makes the row a
// button, and chevron marks a row that opens something. `multiline` lets long values wrap.
export function GroupedRow({ lock, icon, iconHint, image, link, tone, after, label, detail, accessory, value, onPress, linkProps, expanded, disabled, chevron = false, multiline = false, wrap = false, singleLine = false, palette: suppliedPalette, children, accessibilityLabel }) {
  const palette = groupPalette(suppliedPalette);
  const labelWidth = useLabelColumn();
  const valueText = value !== undefined
    ? <Text numberOfLines={singleLine ? 1 : undefined} style={[styles.rowValue, labelWidth && styles.columnText, { color: palette.textSecondary }]}>{value}</Text>
    : null;
  // C-ROW: a multiline (facts) row keeps its title whole; its value takes the rest of the line.
  const whole = multiline && !labelWidth;
  const content = <>
    <RowLabel whole={whole} singleLine={singleLine} lock={lock} icon={icon} iconHint={iconHint} image={image} link={link} tone={tone} after={after} label={label} detail={detail} palette={palette} />
    {/* Material rows show no disclosure chevron; the row itself is pressable. */}
    {chevron && !ANDROID ? <View style={styles.expandEnd}>
      {valueText}
      {children}
      <Icon spec={actionIcons.chevronRight} color={palette.textMuted} size={16} />
    </View> : labelWidth ? <View style={styles.columnValue}>{valueText}{children}</View> : <>{valueText}{children}</>}
  </>;
  // `wrap` lets wide trailing controls drop under the label rather than be cut off on a narrow sheet.
  const rowStyle = [styles.groupRow, singleLine && { gap: 4 }, multiline && styles.groupRowMultiline, wrap && styles.groupRowWrap, labelWidth && styles.columnRow];
  // `accessory` is a second target beside the row, so it is never nested inside it.
  const beside = row => accessory ? <View style={styles.rowBeside}>
    <View style={styles.rowMain}>{row}</View>{accessory}
  </View> : row;
  if (!onPress && !linkProps) return beside(<View style={rowStyle} accessible={Boolean(iconHint)}
    accessibilityLabel={accessibilityLabel} accessibilityHint={iconHint}>{content}</View>);
  // linkProps (web: href) keeps a row that navigates a real link.
  return beside(<Pressable accessibilityRole={linkProps ? 'link' : 'button'} accessibilityLabel={accessibilityLabel || label}
    {...linkProps} disabled={disabled} aria-expanded={expanded} accessibilityHint={iconHint} accessibilityState={{ expanded, disabled }}
    onPress={onPress}
    style={({ pressed }) => [rowStyle, pressed && { opacity: 0.72 }]}>{content}</Pressable>);
}

// The overflow menu beside a row: actions are { label, onPress, destructive }.
export function RowMenu({ actions, label, closeLabel, palette: suppliedPalette }) {
  const palette = groupPalette(suppliedPalette);
  const trigger = useRef(null);
  const [anchor, setAnchor] = useState(null);
  function showMenu() {
    trigger.current?.measureInWindow((x, y, width, height) => setAnchor({ x, y, width, height }));
  }
  return <View ref={trigger} collapsable={false}>
    <IconButton icon={actionIcons.ellipsis} label={label} size={48} onPress={showMenu}
      palette={{ ...palette, surface: 'transparent', surfaceHover: palette.surfaceStrong }} />
    {anchor ? <DropdownMenu open anchor={anchor} palette={palette} onClose={() => setAnchor(null)} closeLabel={closeLabel}>
      {actions.map(action => <DropdownItem key={action.label} label={action.label}
        danger={action.destructive} palette={palette} onPress={() => { setAnchor(null); action.onPress(); }} />)}
    </DropdownMenu> : null}
  </View>;
}

// Separate sibling targets keep the action menu accessible when the title opens an editor.
export function ManagementRow({ title, detail, primary, actions = [], menuLabel, closeLabel, palette: suppliedPalette }) {
  const palette = groupPalette(suppliedPalette);
  return <View style={styles.groupRow}>
    <Pressable accessibilityRole="button" accessibilityLabel={primary.label} onPress={primary.onPress}
      style={({ pressed }) => [styles.manageBody, { opacity: pressed ? 0.65 : 1 }]}>
      <Text style={[styles.rowLabelText, { color: palette.text }]}>{title}</Text>
      {detail ? <Text style={[styles.manageDetail, { color: palette.textSecondary }]}>{detail}</Text> : null}
    </Pressable>
    {actions.length ? <RowMenu actions={[primary, ...actions]} label={menuLabel} closeLabel={closeLabel} palette={suppliedPalette} /> : null}
  </View>;
}

// The Collection Summary's disclosure as a row. The row keeps its label and an arrow; opening it
// lists the items beneath in the Summary's small breakdown style (colour swatch, name, count).
// Every item gets a swatch (`swatch: false` omits it); a `count` shows only when the server supplied it,
// `value` is free text in the same place (a duration, a percentage); `onPress` makes a link. Rows that carry values
// A row with no items is a plain row.
// `info` ({ label, onPress }) adds a small i button right after the label that opens a link.
// A row with its own controls (`action`, or a `link` title) cannot be one big button, so only the
// arrow opens it; `children` then replaces the breakdown (for example one row per season).
export function ExpandableRow({ icon, image, link, action, label, summary, items = [], info, busyLabel, palette: suppliedPalette, children }) {
  const [expanded, setExpanded] = useState(false);
  const palette = groupPalette(suppliedPalette);
  const expandable = items.length > 0 || React.Children.count(children) > 0;
  const separate = Boolean(action || link);
  if (!expandable) return <GroupedRow icon={icon} image={image} link={link} label={label} palette={palette}>{action}</GroupedRow>;
  const toggle = () => setExpanded(value => !value);
  const toggleLabel = [label, summary, busyLabel, expanded ? 'collapse' : 'expand'].filter(Boolean).join(', ');
  const arrow = <View style={expanded ? { transform: [{ rotate: '180deg' }] } : undefined}>
    <Icon spec={actionIcons.chevronDown} size={16} color={palette.textMuted} />
  </View>;
  return <View>
    <GroupedRow icon={icon} image={image} link={link} label={label} palette={palette}
      after={info ? <Pressable accessibilityRole="link" accessibilityLabel={info.label} onPress={info.onPress} hitSlop={10}>
        <Icon spec={actionIcons.info} size={infoIconSize(textRoles.cardTitle.fontSize)} color={palette.textMuted} />
      </Pressable> : undefined}
      accessibilityLabel={separate ? undefined : toggleLabel}
      expanded={separate ? undefined : expanded} onPress={separate ? undefined : toggle}>
      <View style={styles.expandEnd}>
        {busyLabel ? <ActivityIndicator size="small" color={palette.textMuted} accessible={false} /> : null}
        {summary ? <Text style={[styles.rowValue, { color: palette.textSecondary }]}>{summary}</Text> : null}
        {/* The arrow sits left of a row's own button, so buttons line up with plain rows. */}
        {separate ? <Pressable accessibilityRole="button" accessibilityLabel={toggleLabel}
          accessibilityState={{ expanded }} aria-expanded={expanded} onPress={toggle} hitSlop={12}>{arrow}</Pressable> : arrow}
        {action}
      </View>
    </GroupedRow>
    {/* C-ROW: the body starts where the label does, so it is indented only past an icon or logo. */}
    {expanded ? children ? <View style={icon || image ? styles.expandRows : null}>{children}</View>
      : <View style={[styles.contextBreakdown, styles.expandBreakdown, { borderColor: palette.border }]}>
        {items.map((item, index) => <BreakdownRow key={item.key} label={item.label} count={item.count} value={item.value}
          swatch={item.swatch === false ? undefined : SWATCHES[index % SWATCHES.length]} onPress={item.onPress} palette={palette} />)}
      </View> : null}
  </View>;
}

// A field holding several names (genres, creators): one row that sums them up and opens a line per
// name beneath it, so a long list costs one row until it is wanted. The last line is always empty;
// typing there adds a name. `value` and `onChangeText` are newline-separated text.
export function GroupedListRow({ icon, lock, label, value, onChangeText, palette: suppliedPalette }) {
  const [open, setOpen] = useState(false);
  const palette = groupPalette(suppliedPalette);
  const names = value ? String(value).split('\n') : [];
  const filled = names.filter(name => name.trim());
  // The count stays whole when the first name has to be cut short.
  const more = filled.length > 1 ? `+${filled.length - 1}` : '';
  const summary = [filled[0] || uiText('None'), more].filter(Boolean).join(' ');
  const emit = next => {
    while (next.length && !next[next.length - 1]) next.pop();
    onChangeText(next.join('\n'));
  };
  return <View>
    <GroupedRow icon={icon} lock={lock} label={label} palette={palette}>
      <Pressable accessibilityRole="button" accessibilityLabel={`${label}, ${summary}, ${open ? 'collapse' : 'expand'}`}
        accessibilityState={{ expanded: open }} aria-expanded={open} onPress={() => setOpen(current => !current)}
        hitSlop={10} style={styles.listSummary}>
        <Text numberOfLines={1} style={[styles.rowValue, styles.listSummaryText, { color: palette.textSecondary }]}>{filled[0] || uiText('None')}</Text>
        {more ? <Text style={[styles.rowValue, { color: palette.textSecondary }]}>{more}</Text> : null}
        <View style={open ? { transform: [{ rotate: '180deg' }] } : undefined}>
          <Icon spec={actionIcons.chevronDown} size={16} color={palette.textMuted} />
        </View>
      </Pressable>
    </GroupedRow>
    {open ? [...names, ''].map((name, index) => <View key={index} style={styles.listLine}>
      <TextInput accessibilityLabel={index < names.length ? `${label} ${index + 1}` : uiMessage('Add to %(value_1)s', label)}
        value={name} placeholder={uiText("Add")} placeholderTextColor={palette.textMuted} selectionColor={palette.accent}
        onChangeText={text => { const next = [...names]; next[index] = text; emit(next); }}
        style={[styles.listInput, { color: palette.textSecondary }]} />
      {index < names.length ? <IconButton icon={actionIcons.x} label={uiMessage('Remove %(value_1)s', name)} size={28}
        onPress={() => emit(names.filter((_, other) => other !== index))}
        palette={{ ...palette, surface: 'transparent', surfaceHover: palette.surfaceStrong, text: palette.textMuted }} /> : null}
    </View>) : null}
  </View>;
}

// A row that opens its own controls beneath itself, inside the same card.
export function DisclosureRow({ icon, label, open, onPress, palette: suppliedPalette, children }) {
  const palette = groupPalette(suppliedPalette);
  return <View>
    <GroupedRow icon={icon} label={label} expanded={open} onPress={onPress} palette={palette}>
      <View style={open ? { transform: [{ rotate: '180deg' }] } : undefined}>
        <Icon spec={actionIcons.chevronDown} size={16} color={palette.textMuted} />
      </View>
    </GroupedRow>
    {open ? <View style={[styles.disclosureBody, { borderColor: palette.border }]}>{children}</View> : null}
  </View>;
}

export function GroupedSwitchRow({ icon, label, help, tone, id, value, onValueChange, disabled = false, palette: suppliedPalette,
  variant, compact = false, children, accessibilityHint, testID }) {
  const palette = groupPalette(suppliedPalette);
  const web = groupedVariant(variant) === 'web';
  const control = <Switch nativeID={id} accessibilityLabel={label} accessibilityHint={accessibilityHint || help}
    value={!!value} disabled={disabled} testID={testID}
    // Web matches the desktop OptionSwitch colors; Expo keeps the system switch look.
    trackColor={web ? { false: palette.surfaceMuted, true: palette.accentStrong } : { false: palette.surfaceStrong, true: palette.accent }}
    thumbColor={web ? (compact && palette.thumb) || (value ? palette.accentContrast : palette.textSecondary) : '#ffffff'}
    activeThumbColor={web ? (compact && palette.thumb) || palette.accentContrast : '#ffffff'}
    onValueChange={onValueChange} />;
  // Compact preferences supply their own icon, text and help. The label and
  // switch are siblings so a pointer press cannot toggle the value twice.
  if (compact) return <View style={[styles.compactSwitch, disabled && styles.disabled]}>
    {children ? <Pressable accessible={false} focusable={false} disabled={disabled}
      style={styles.switchLabel} onPress={() => onValueChange?.(!value)}>{children}</Pressable> : null}
    {control}
  </View>;
  const row = <GroupedRow icon={icon} label={label} tone={tone} palette={palette}>
    <View style={styles.switchSlot}>{control}</View>
  </GroupedRow>;
  if (!help) return row;
  return <View style={disabled && styles.disabled}>
    {row}
    <Text style={[styles.switchHelp, { color: palette.textMuted }]}>{help}</Text>
  </View>;
}

// `renderPicker` lets a platform supply its own control (iOS passes the Liquid Glass
// menu); the shared SelectField is used everywhere else.
export function GroupedSelectRow({ icon, label, detail, after, help, error, required = false, renderPicker, palette: suppliedPalette, ...select }) {
  const palette = groupPalette(suppliedPalette);
  const labelWidth = useLabelColumn();
  return <View style={select.disabled && styles.disabled}>
    <GroupedRow icon={icon} label={required ? `${label} *` : label} detail={detail} after={after} palette={palette}>
      {renderPicker ? renderPicker({ label, value: select.value, options: select.options, palette,
        customOptions: select.customOptions, customLabel: select.customLabel,
        searchPlaceholder: select.searchPlaceholder,
        onChange: value => select.onChange?.({ target: { value } }) })
        : <SelectField labelHidden label={label} palette={palette} menuAlign={labelWidth ? 'start' : undefined} {...select}
          triggerStyle={[styles.selectTrigger, labelWidth && styles.columnTrigger]} triggerTextStyle={[styles.rowValue, labelWidth && styles.columnText, { color: palette.textSecondary }]} />}
    </GroupedRow>
    {help ? <Text style={[styles.switchHelp, { color: palette.textMuted }]}>{help}</Text> : null}
    {error ? <Text accessibilityLiveRegion="polite" style={[styles.rowError, { color: palette.danger }]}>{error}</Text> : null}
  </View>;
}

// An editable field's leading icon is its lock: tapping it swaps the field's icon for a closed
// lock, and locked values survive provider refreshes. It takes no width of its own.
function FieldLock({ icon, label, locked, onPress, palette: suppliedPalette }) {
  const palette = groupPalette(suppliedPalette);
  return <IconButton icon={locked ? actionIcons.lock : icon || actionIcons.unlock} toggled={locked} onPress={onPress}
    size={20} iconSize={20} label={locked ? uiMessage('Unlock %(value_1)s', label) : uiMessage('Lock %(value_1)s', label)}
    palette={{ ...palette, surface: 'transparent', surfaceHover: palette.surfaceStrong, text: locked ? palette.accent : palette.textMuted }} />;
}

// `multiline` stacks a growing text box under the label, for synopses and name lists.
// `secure` hides the typed value; `masked` marks a stored one that is never sent here.
export function GroupedTextRow({ icon, label, value, onChangeText, onFocus, onBlur, placeholder, keyboardType, maxLength, editable = true, required = false, multiline = false, error, help, masked, secure = false, id, autoComplete, autoCapitalize, lock, palette: suppliedPalette }) {
  const palette = groupPalette(suppliedPalette);
  const labelWidth = useLabelColumn();
  if (multiline) return <View style={styles.rowStacked}>
    <RowLabel lock={lock} icon={icon} label={required ? `${label} *` : label} palette={palette} />
    <TextInput accessibilityLabel={label} editable={editable} multiline numberOfLines={3} maxLength={maxLength}
      onChangeText={onChangeText} onFocus={onFocus} placeholder={placeholder}
      placeholderTextColor={palette.textMuted} selectionColor={palette.accent}
      value={value == null ? '' : String(value)}
      style={[styles.rowArea, { color: palette.textSecondary, opacity: editable ? 1 : 0.6 }]} />
    {help ? <Text style={[styles.switchHelp, { color: palette.textMuted }]}>{help}</Text> : null}
    {error ? <Text accessibilityLiveRegion="polite" style={[styles.rowError, { color: palette.danger }]}>{error}</Text> : null}
  </View>;
  return <View>
    <GroupedRow lock={lock} icon={icon} label={required ? `${label} *` : label} palette={palette}>
      {masked ? <Text style={[styles.rowValue, { color: palette.textMuted }]}>{masked}</Text> : null}
      <TextInput accessibilityLabel={label} aria-invalid={error ? true : undefined} editable={editable}
        nativeID={id} secureTextEntry={secure} autoComplete={autoComplete} autoCapitalize={autoCapitalize}
        autoCorrect={autoCapitalize === 'none' ? false : undefined}
        keyboardType={keyboardType} maxLength={maxLength} onChangeText={onChangeText} onFocus={onFocus} onBlur={onBlur} placeholder={placeholder}
        placeholderTextColor={palette.textMuted} selectionColor={palette.accent}
        value={value == null ? '' : String(value)}
        style={[styles.rowInput, labelWidth && styles.columnText, { color: palette.textSecondary, opacity: editable ? 1 : 0.6 }]} />
    </GroupedRow>
    {help ? <Text style={[styles.switchHelp, { color: palette.textMuted }]}>{help}</Text> : null}
    {error ? <Text accessibilityLiveRegion="polite" style={[styles.rowError, { color: palette.danger }]}>{error}</Text> : null}
  </View>;
}

// Props-only presentation shared by native and web adapters.
// The Collection Summary card: a title, a segmented bar, one line under it and a breakdown
// that opens. The Statistics insight sheets and the List Information panel draw their
// sections with it. `segments={null}` leaves the bar out for a section with nothing to split.
export function BreakdownCard({ title, meta, segments = [], fill = 100, caption, label, defaultExpanded = false, palette: suppliedPalette, variant, children }) {
  const [expanded, setExpanded] = useState(defaultExpanded);
  const palette = groupPalette(suppliedPalette);
  return <CardSurface palette={palette} variant={variant}>
    <Pressable accessibilityRole="button" accessibilityState={{ expanded }} aria-expanded={expanded}
      accessibilityLabel={`${title}, ${expanded ? uiText('collapse') : uiText('expand')} ${label}`}
      onPress={() => setExpanded(value => !value)} style={styles.contextSummary}>
      <View style={styles.contextHeader}>
        <Text style={[styles.contextTitle, { color: palette.text }]}>{title}</Text>
        <View style={styles.contextDisclosure}>
          {meta ? <Text style={[styles.contextMeta, { color: palette.textMuted }]}>{meta}</Text> : null}
          <View style={expanded ? { transform: [{ rotate: '180deg' }] } : undefined}><Icon spec={actionIcons.chevronDown} size={18} color={palette.textMuted} /></View>
        </View>
      </View>
      {segments ? <View style={[styles.contextBar, { backgroundColor: palette.surfaceStrong }]}>
        <View style={{ width: `${fill}%`, flexDirection: 'row' }}>
          {segments.map(segment => <View key={segment.key} style={{ flex: segment.value, backgroundColor: segment.color }} />)}
        </View>
      </View> : null}
      {caption ? <Text style={[styles.contextMeta, { color: palette.textMuted }]}>{caption}</Text> : null}
    </Pressable>
    {expanded ? <View style={[styles.contextBreakdown, { borderColor: palette.border }]}>{children}</View> : null}
  </CardSurface>;
}

const styles = StyleSheet.create({
  groupSection: { gap: 10, minWidth: 0 },
  groupColumns: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'flex-start', gap: 24 },
  // A group is never wider than a form (L-WIDTH), so a value stays near its label.
  groupColumn: { flexGrow: 1, flexShrink: 1, minWidth: 0, maxWidth: 720 },
  // A tile in a grid takes the height of its row.
  collectionSurfaceFill: { flexGrow: 1, justifyContent: 'center' },
  explanation: { gap: 2, alignItems: 'flex-start', alignSelf: 'stretch' },
  explanationMore: { fontWeight: '600', paddingTop: 0 },
  headingLine: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
  headingText: { flexShrink: 1, minWidth: 0 },
  groupNote: { fontSize: 13, lineHeight: 18 },
  groupNoteNative: { paddingHorizontal: 16 },
  groupBody: { paddingVertical: 14, gap: 12, minWidth: 0 },
  rowTitles: { flexShrink: 1, minWidth: 0, gap: 2, paddingVertical: 8 },
  rowDetail: { fontSize: 13, lineHeight: 18 },
  listSummary: { flex: 1, minWidth: 0, flexDirection: 'row', alignItems: 'center', justifyContent: 'flex-end', gap: 6 },
  listSummaryText: { flexShrink: 1 },
  listLine: { flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 44, paddingLeft: 44, paddingRight: 12 },
  listInput: { flex: 1, minWidth: 0, fontSize: 16, paddingVertical: 8 },
  rowBeside: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  rowMain: { flex: 1, minWidth: 0 },
  groupRows: { paddingHorizontal: 16 },
  manageBody: { flex: 1, minWidth: 0, justifyContent: 'center', minHeight: 50, gap: 4, paddingVertical: 10 },
  manageDetail: { fontSize: 14, lineHeight: 19 },
  groupRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12, minHeight: 50 },
  expandBreakdown: { marginTop: 0, paddingBottom: 14 },
  expandRows: { paddingLeft: 28 },
  rowImage: { width: 20, height: 20, borderRadius: 4 },
  rowLabelHovered: { textDecorationLine: 'underline' },
  expandEnd: { flexDirection: 'row', alignItems: 'center', gap: 8, flexShrink: 1 },
  groupRowMultiline: { paddingVertical: 8 },
  // C-ROW.8. The label column's width comes from the group.
  columnRow: { minHeight: 42, justifyContent: 'flex-start', gap: 12 },
  columnValue: { flex: 1, minWidth: 0, flexDirection: 'row', alignItems: 'center' },
  columnText: { fontSize: 14, textAlign: 'left' },
  groupRowWrap: { flexWrap: 'wrap', rowGap: 4, paddingVertical: 8 },
  rowLabel: { flexDirection: 'row', alignItems: 'center', gap: 8, flexShrink: 1 },
  rowIcon: { width: 20, flexShrink: 0, alignItems: 'center' },
  rowLabelWhole: { flexShrink: 0, maxWidth: '100%' },
  rowLabelText: { fontSize: textRoles.cardTitle.fontSize, flexShrink: 1 },
  rowValue: { fontSize: 16, flexShrink: 1, textAlign: 'right' },
  rowDivider: { height: 1, opacity: 0.4 },
  rowStacked: { paddingVertical: 12, gap: 8 },
  disclosureBody: { borderTopWidth: 1, paddingVertical: 12, gap: 12 },
  rowArea: { minHeight: 66, fontSize: 16, lineHeight: 22, textAlignVertical: 'top' },
  rowInput: { flex: 1, minWidth: 80, fontSize: 16, textAlign: 'right', paddingVertical: 0 },
  rowError: { fontSize: 12, lineHeight: 17, paddingBottom: 8 },
  disabled: { opacity: 0.65 },
  switchHelp: { fontSize: 13, lineHeight: 18, paddingBottom: 12 },
  compactSwitch: { flexDirection: 'row', alignItems: 'center', minHeight: 24 },
  switchLabel: { flex: 1, paddingRight: 12, justifyContent: 'center', alignSelf: 'stretch' },
  switchSlot: { height: 50, justifyContent: 'center', alignItems: 'center' },
  columnTrigger: { paddingLeft: 0 },
  selectTrigger: { borderWidth: 0, backgroundColor: 'transparent', paddingHorizontal: 0, paddingVertical: 0 },
  contextSection: { gap: 10 },
  contextLabel: { fontSize: 15, paddingLeft: 16 },
  contextLabelWeb: { paddingLeft: 0, fontSize: 12, fontWeight: '600', textTransform: 'uppercase', letterSpacing: 0.5 },
  collectionSurfaceWeb: { borderRadius: 8, borderWidth: 1 },
  // Rows stay 50 high, not Material's 56: taller rows push a sheet's footer off its half detent.
  collectionSurfaceAndroid: { borderRadius: 16 },
  contextSummary: { gap: 12 },
  contextDisclosure: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  collectionSurface: { borderRadius: 24, overflow: 'hidden' },
  collectionSurfacePadded: { padding: 16 },
  collectionSurfaceContent: { gap: 12 },
  contextHeader: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
  contextTitle: { fontSize: textRoles.cardTitle.fontSize, flexShrink: 1 },
  contextMeta: { fontSize: textRoles.meta.fontSize, flexShrink: 1, minWidth: 0 },
  contextBar: { height: 8, borderRadius: 4, overflow: 'hidden', flexDirection: 'row' },
  contextBreakdown: { borderTopWidth: 1, paddingTop: 12, gap: 10 },
  contextRow: { flexDirection: 'row', alignItems: 'center', gap: 8, width: '100%' },
  contextSwatch: { width: 8, height: 8, borderRadius: 2 },
  // minWidth keeps the label readable at large text sizes, where a long trailing value would otherwise take the whole row.
contextRowLabel: { flex: 1, minWidth: '35%', fontSize: denseItemSize },
  entryGroupWebContent: { padding: 16 },
  entryGroupFlushY: { paddingVertical: 0 },
});
