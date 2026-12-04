import { StyleSheet } from 'react-native';
export const C = { green: '#18A957', pale: '#EAF8F0', ink: '#20252B', muted: '#858D95', line: '#E8ECE9', bg: '#F7F9F8', red: '#DC5353', white: '#FFFFFF' };
export const S = StyleSheet.create({
  page: { flex: 1, backgroundColor: C.bg }, scroll: { padding: 20, paddingBottom: 36, gap: 16, maxWidth: 680, width: '100%', alignSelf: 'center' },
  title: { color: C.ink, fontSize: 25, fontWeight: '800' }, sub: { color: C.muted, fontSize: 14, lineHeight: 21 },
  card: { backgroundColor: C.white, borderWidth: 1, borderColor: C.line, borderRadius: 20, padding: 18, gap: 10 },
  button: { minHeight: 50, borderRadius: 14, backgroundColor: C.green, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 18 },
  buttonText: { color: C.white, fontSize: 15, fontWeight: '700' },
  secondary: { backgroundColor: C.pale }, secondaryText: { color: C.green },
  text: { color: C.ink, fontSize: 15 }, chip: { paddingHorizontal: 12, paddingVertical: 8, borderRadius: 20, backgroundColor: C.pale },
  input: { minHeight: 48, borderRadius: 12, borderWidth: 1, borderColor: C.line, backgroundColor: C.white, paddingHorizontal: 14, color: C.ink },
});
