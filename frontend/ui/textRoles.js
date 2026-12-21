// F-TYPE (docs/architecture/ui-design-components.md): components ask for a role and
// each platform supplies the size. Web, iOS (HIG) and Android (M3) keep their own
// type ramps, so the values differ on purpose. textRoles.web/.ios/.android.js pick
// a column; this file also serves tools that do not resolve platform files.
export const textRoleTable = {
  display: {
    web: { fontSize: 36, lineHeight: 40, fontWeight: '700' },
    ios: { fontSize: 34, lineHeight: 41, fontWeight: '700' },
    android: { fontSize: 36, lineHeight: 44, fontWeight: '500' },
  },
  pageTitle: {
    web: { fontSize: 28, lineHeight: 34, fontWeight: '700' },
    ios: { fontSize: 28, lineHeight: 34, fontWeight: '700' },
    android: { fontSize: 28, lineHeight: 36, fontWeight: '500' },
  },
  sectionTitle: {
    web: { fontSize: 20, lineHeight: 28, fontWeight: '600' },
    ios: { fontSize: 20, lineHeight: 25, fontWeight: '600' },
    android: { fontSize: 22, lineHeight: 28, fontWeight: '500' },
  },
  sheetTitle: {
    web: { fontSize: 18, lineHeight: 26, fontWeight: '600' },
    ios: { fontSize: 17, lineHeight: 22, fontWeight: '600' },
    android: { fontSize: 22, lineHeight: 28, fontWeight: '400' },
  },
  dialogTitle: {
    web: { fontSize: 18, lineHeight: 26, fontWeight: '600' },
    ios: { fontSize: 17, lineHeight: 22, fontWeight: '600' },
    android: { fontSize: 24, lineHeight: 32, fontWeight: '400' },
  },
  cardTitle: {
    web: { fontSize: 16, lineHeight: 22, fontWeight: '600' },
    ios: { fontSize: 17, lineHeight: 22, fontWeight: '600' },
    android: { fontSize: 16, lineHeight: 24, fontWeight: '500' },
  },
  body: {
    web: { fontSize: 14, lineHeight: 20, fontWeight: '400' },
    ios: { fontSize: 17, lineHeight: 22, fontWeight: '400' },
    android: { fontSize: 16, lineHeight: 24, fontWeight: '400' },
  },
  secondary: {
    web: { fontSize: 13, lineHeight: 18, fontWeight: '400' },
    ios: { fontSize: 15, lineHeight: 20, fontWeight: '400' },
    android: { fontSize: 14, lineHeight: 20, fontWeight: '400' },
  },
  meta: {
    web: { fontSize: 12, lineHeight: 16, fontWeight: '400' },
    ios: { fontSize: 13, lineHeight: 18, fontWeight: '400' },
    android: { fontSize: 12, lineHeight: 16, fontWeight: '400' },
  },
  caption: {
    web: { fontSize: 11, lineHeight: 16, fontWeight: '400' },
    ios: { fontSize: 12, lineHeight: 16, fontWeight: '400' },
    android: { fontSize: 11, lineHeight: 16, fontWeight: '500' },
  },
  label: {
    web: { fontSize: 14, lineHeight: 20, fontWeight: '600' },
    ios: { fontSize: 17, lineHeight: 22, fontWeight: '600' },
    android: { fontSize: 14, lineHeight: 20, fontWeight: '500' },
  },
  groupLabel: {
    web: { fontSize: 12, lineHeight: 16, fontWeight: '600' },
    ios: { fontSize: 13, lineHeight: 18, fontWeight: '400' },
    android: { fontSize: 14, lineHeight: 20, fontWeight: '500' },
  },
  metric: {
    web: { fontSize: 20, lineHeight: 28, fontWeight: '700' },
    ios: { fontSize: 22, lineHeight: 28, fontWeight: '700' },
    android: { fontSize: 22, lineHeight: 28, fontWeight: '500' },
  },
};

const size = ({ fontSize, fontWeight }) => ({ fontSize, fontWeight });

export function rolesFor(platform) {
  const roles = Object.fromEntries(Object.entries(textRoleTable).map(([name, values]) => [name, values[platform]]));
  const web = platform === 'web';
  return {
    textRoles: roles,
    // The label of a dense line inside a card; the native body ramp is too large for it.
    denseItemSize: (web ? roles.body : roles.secondary).fontSize,
    // Web keeps its established title sizes; 20 and 24 have no matching role.
    titleSizes: {
      compact: size(roles.cardTitle),
      dialog: size(roles.dialogTitle),
      sheet: web ? { fontSize: 20, fontWeight: '600' } : size(roles.sheetTitle),
      bar: web ? { fontSize: 24, fontWeight: '600' } : size(roles.sectionTitle),
      heading: web ? { fontSize: 24, fontWeight: '700' } : size(roles.pageTitle),
      page: size(roles.pageTitle),
    },
  };
}

const roles = rolesFor('web');

export const textRoles = roles.textRoles;
export const denseItemSize = roles.denseItemSize;
export const titleSizes = roles.titleSizes;
