import { uiCount, uiLabels } from './uiText';
import React, { useRef, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { Badge } from './Badge';
import { Button } from './Button';
import { DropdownItem, DropdownMenu } from './DropdownMenu';
import { Icon } from './Icon';
import { Title } from './Title';
import { actionIcons } from './actionIcons';
import { themePalette } from './themePalette';

const defaultPalette = themePalette([
  'text', 'textMuted', 'textSecondary', 'border', 'surface', 'surfaceStrong', 'accent', 'accentStrong',
  'accentText', 'danger', 'disabled', 'overlay',
]);

const defaultLabels = uiLabels({
  addItem: 'Add Item',
  more: 'Members',
  exportCsv: 'Export CSV',
  info: 'List information',
  menu: 'More list actions',
  public: 'Public',
  unlisted: 'Unlisted',
  smart: 'Smart',
  collaborators: 'collaborators',
  done: 'done',
});

/** The split button's caret and the shared dropdown it opens. iOS hands the header its system menu instead. */
export function ListMenuButton({ label, entries, colors }) {
  const caret = useRef(null);
  const [anchor, setAnchor] = useState(null);
  const closeMenu = () => setAnchor(null);
  return <>
    <Pressable
      ref={caret}
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ expanded: Boolean(anchor) }}
      onPress={() => caret.current?.measureInWindow((x, y, width, height) => setAnchor({ x, y, width, height }))}
      style={styles.caretButton}>
      <Icon spec={actionIcons.chevronDown} size={16} color={colors.accentText} />
    </Pressable>
    <DropdownMenu open={Boolean(anchor)} anchor={anchor} onClose={closeMenu} palette={colors}
      closeLabel={label} estimatedHeight={entries.length * 44}>
      {entries.map(entry => <DropdownItem key={entry.key} label={entry.label} palette={colors}
        onPress={() => { closeMenu(); entry.onPress?.(); }} />)}
    </DropdownMenu>
  </>;
}

export function ListHeader({
  list,
  palette,
  labels,
  onAddItem,
  onExport,
  onMore,
  onEdit,
  onInfo = null,
  menu = null,
  renderMenu = props => <ListMenuButton {...props} />,
  trailing = null,
}) {
  const colors = { ...defaultPalette, ...palette };
  const text = { ...defaultLabels, ...labels };
  const nestedList = list.isSmart || (list.source && list.source !== 'local');
  return (
    <View style={styles.header}>
      <View style={styles.titleRow}>
        <Title size="heading" level={1} color={colors.text}>{list.name}</Title>
        {onInfo ? <Pressable accessibilityRole="button" accessibilityLabel={text.info}
          accessibilityHint={text.info} onPress={onInfo} style={styles.infoButton}>
          <Icon spec={actionIcons.info} size={18} color={colors.textMuted} />
        </Pressable> : null}
      </View>
      <View style={styles.metaRow}>
        <Text style={[styles.meta, { color: colors.textMuted }]}>
          {uiCount('%(count)s item', '%(count)s items', list.itemsCount)}
        </Text>
        {list.completionPercent != null && (
          <Text style={[styles.meta, { color: colors.textMuted }]}>
            • {list.completionPercent}% {text.done}
          </Text>
        )}
        {(list.visibility === 'public' || list.visibility === 'unlisted') && (
          <Badge
            label={list.visibility === 'unlisted' ? text.unlisted : text.public}
            tone="outline"
            palette={{ outline: { borderColor: colors.border, color: colors.textSecondary } }}
          />
        )}
        {list.isSmart && (
          <Badge
            label={text.smart}
            tone="outline"
            palette={{ outline: { borderColor: colors.border, color: colors.textSecondary } }}
          />
        )}
        {list.source && list.source !== 'local' && (
          <Badge
            label={list.sourceLabel || list.source}
            tone="outline"
            palette={{ outline: { borderColor: colors.border, color: colors.textSecondary } }}
          />
        )}
        {list.role && list.role !== 'Owner' && (
          <Badge
            label={list.role}
            tone="outline"
            palette={{ outline: { borderColor: colors.border, color: colors.textSecondary } }}
          />
        )}
        {list.memberCount > 1 && (
          <Badge
            label={uiCount('%(count)s collaborator', '%(count)s collaborators', list.memberCount)}
            tone="outline"
            palette={{ outline: { borderColor: colors.border, color: colors.textSecondary } }}
          />
        )}
      </View>
      <View style={styles.actions}>
        {menu && list.canEdit ? (
          <>
            <View style={styles.split}>
              {!nestedList ? <Pressable
                accessibilityRole="button"
                accessibilityLabel={text.addItem}
                onPress={onAddItem}
                style={[styles.splitMain, { backgroundColor: colors.accentStrong }]}>
                <Icon spec={actionIcons.listAdd} size={18} color={colors.accentText} />
                <Text style={[styles.splitText, { color: colors.accentText }]}>{text.addItem}</Text>
              </Pressable> : <View style={styles.splitMain} />}
              <View style={[styles.splitCaret, { backgroundColor: colors.accentStrong, borderLeftColor: colors.accent }]}>
                {renderMenu({ label: text.menu, entries: menu, colors })}
              </View>
            </View>
            {trailing}
          </>
        ) : (
          <>
            {list.canEdit ? (
              <>
                {!nestedList && (
                  <Button label={text.addItem} tone="primary" onPress={onAddItem} />
                )}
                <Button label={text.more} tone="surface" onPress={onMore} />
              </>
            ) : (
              <>
                <Button label={text.exportCsv} tone="primary" onPress={onExport} />
                <Button label={text.more} tone="surface" onPress={onMore} />
              </>
            )}
            {trailing}
          </>
        )}
      </View>
      {list.description ? <Text style={[styles.description, { color: colors.textSecondary }]}>{list.description}</Text> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  header: { gap: 8 },
  titleRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  infoButton: { width: 36, height: 36, alignItems: 'center', justifyContent: 'center' },
  metaRow: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 6 },
  meta: { fontSize: 13 },
  description: { fontSize: 14, lineHeight: 20 },
  actions: { flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 4 },
  split: { flex: 1, flexDirection: 'row', borderRadius: 10, overflow: 'hidden' },
  splitMain: { flex: 1, flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8, minHeight: 44 },
  splitText: { fontSize: 15, fontWeight: '600' },
  splitCaret: { width: 44, alignItems: 'center', justifyContent: 'center', borderLeftWidth: 1 },
  caretButton: { alignSelf: 'stretch', flex: 1, alignItems: 'center', justifyContent: 'center' },
});
