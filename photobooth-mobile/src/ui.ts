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

export const Studio = StyleSheet.create({
  section: { gap: 12 },
  heading: { color: '#172822', fontSize: 21, lineHeight: 27, fontWeight: '800' },
  caption: { color: '#52655b', fontSize: 13, lineHeight: 19 },
  panel: { backgroundColor: C.white, borderColor: '#dbe8e0', borderWidth: 1, borderRadius: 18, padding: 12, gap: 12 },
  media: { backgroundColor: '#eaf2ed', height: 246, width: '100%', borderRadius: 14, overflow: 'hidden' },
  liveMedia: { backgroundColor: '#dfeae3', aspectRatio: 4 / 3, width: '100%', maxHeight: 360, borderRadius: 14, overflow: 'hidden' },
  countdownLayer: { ...StyleSheet.absoluteFill, alignItems: 'center', justifyContent: 'center' },
  countdownBadge: { minWidth: 84, paddingHorizontal: 14, paddingVertical: 9, borderRadius: 18, alignItems: 'center', backgroundColor: 'rgba(13,35,25,0.82)' },
  countdownNumber: { color: C.white, fontSize: 44, lineHeight: 49, fontWeight: '800' },
  countdownLabel: { color: C.white, fontSize: 13, fontWeight: '700' },
  tabs: { flexDirection: 'row', gap: 4, padding: 4, borderRadius: 13, backgroundColor: '#eaf2ed' },
  tab: { flex: 1, minHeight: 40, paddingHorizontal: 6, borderRadius: 10, alignItems: 'center', justifyContent: 'center' },
  tabSelected: { backgroundColor: '#176644' },
  tabText: { color: '#285243', fontWeight: '700', fontSize: 13, textAlign: 'center' },
  tabSelectedText: { color: C.white },
  actions: { flexDirection: 'row', alignItems: 'stretch', gap: 8 },
  primary: { backgroundColor: '#176644' },
  disabled: { opacity: 0.48 },
  tile: { padding: 4, gap: 4, borderWidth: 1, borderColor: '#dbe8e0', borderRadius: 12 },
  tileSelected: { borderColor: '#176644', backgroundColor: '#eaf6ee' },
  tileLabel: { color: '#24483a', textAlign: 'center', fontWeight: '700', fontSize: 12 },
});
