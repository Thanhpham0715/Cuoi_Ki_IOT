import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { GuestImage } from '@/components/GuestImage';
import { S, Studio } from '@/src/ui';

type PackageAsset = { id: string; name: string; kind: 'frame' | 'filter' | 'sticker'; image_url?: string | null; config?: { slots?: number[][] } };
export type CapturePackage = {
  id: string; name: string; description: string; amount: number; currency: string; provider: string;
  photo_count?: number; revision?: number; cover_url?: string | null; assets?: PackageAsset[];
};

type Props = {
  origin: string; packages: CapturePackage[] | null; shown: CapturePackage | null;
  busy: boolean; error: string; onRetry: () => void;
  onView: (item: CapturePackage) => void; onConfirm: (item: CapturePackage) => void;
};

function price(item: CapturePackage) {
  return item.provider === 'simulated' ? 'Không thu tiền'
    : new Intl.NumberFormat('vi-VN', { style: 'currency', currency: item.currency }).format(item.amount);
}

const groups = [{ kind: 'frame', name: 'Khung ảnh', unit: 'khung' },
  { kind: 'filter', name: 'Filter màu', unit: 'filter' },
  { kind: 'sticker', name: 'Sticker', unit: 'sticker' }] as const;

export function PackagePicker({ origin, packages, shown, busy, error, onRetry, onView, onConfirm }: Props) {
  if (error) return <View style={Studio.section}>
    <Text accessibilityRole="alert" style={Studio.caption}>{error}</Text>
    <Pressable accessibilityRole="button" onPress={onRetry} style={[S.button, S.secondary]}>
      <Text style={[S.buttonText, S.secondaryText]}>Tải lại gói chụp</Text>
    </Pressable>
  </View>;
  if (!packages) return <Text style={Studio.caption}>Đang tải gói chụp…</Text>;
  if (!packages.length) return <Text style={Studio.caption}>Chưa có gói đang mở bán.</Text>;

  const current = packages.find(item => item.id === shown?.id);
  return <View style={Studio.section}>
    <Text accessibilityRole="header" style={Studio.heading}>Chọn gói chụp · {packages.length} gói</Text>
    {packages.map(item => {
      const cover = item.cover_url || item.assets?.find(asset => asset.kind === 'frame' && asset.image_url)?.image_url;
      const selected = current?.id === item.id;
      const counts = groups.flatMap(group => {
        const count = item.assets?.filter(asset => asset.kind === group.kind && asset.id !== 'original').length || 0;
        return count ? [`${count} ${group.unit}`] : [];
      });
      return <Pressable key={item.id} accessibilityRole="button" accessibilityLabel={`Xem chi tiết ${item.name}`}
        accessibilityState={{ selected, disabled: busy }}
        disabled={busy} onPress={() => onView(item)}
        style={({ pressed }) => [Detail.card, selected && Detail.selected, pressed && Detail.pressed]}>
        {!!cover && <View style={Detail.thumbWrap}><GuestImage uri={origin + cover} resizeMode={item.cover_url ? 'cover' : 'contain'} style={Detail.thumb} /></View>}
        <View style={Detail.content}>
          <Text style={Detail.groupTitle}>{item.name}</Text>
          <Text style={Detail.cardPrice}>{price(item)}{item.photo_count ? ` · ${item.photo_count} ảnh` : ''}</Text>
          {counts.length > 0 && <Text style={Studio.caption}>{counts.join(' · ')}</Text>}
          <Text style={Detail.action}>{selected ? 'Đang xem' : 'Xem chi tiết ›'}</Text>
        </View>
      </Pressable>;
    })}
    {current && <>
      <View style={Detail.hero}>
        {!!current.cover_url && <GuestImage uri={origin + current.cover_url} style={Detail.cover} resizeMode="cover" />}
        <View style={Detail.heroText}>
          <Text accessibilityRole="header" style={Detail.title}>{current.name}</Text>
          <Text style={Detail.price}>{price(current)}</Text>
          {!!current.photo_count && <Text style={Detail.heroMeta}>{current.photo_count} ảnh trong một lượt chụp</Text>}
          {!!current.description && <Text style={Detail.heroMeta}>{current.description}</Text>}
        </View>
      </View>
      <Pressable accessibilityRole="button" disabled={busy || (current.provider !== 'simulated' && current.amount <= 0)}
        onPress={() => onConfirm(current)} style={[S.button, Studio.primary, busy && Studio.disabled]}>
        <Text style={S.buttonText}>{busy ? 'Đang xác nhận…' : 'Chọn gói này'}</Text>
      </Pressable>
      {groups.map(group => {
        const assets = current.assets?.filter(asset => asset.kind === group.kind) || [];
        if (!assets.length) return null;
        const count = assets.filter(asset => asset.id !== 'original').length;
        return <View key={group.kind} style={Studio.panel}>
          <Text accessibilityRole="header" style={Detail.groupTitle}>{group.name}{count ? ` · ${count}` : ''}</Text>
          <ScrollView horizontal keyboardShouldPersistTaps="handled" contentContainerStyle={Detail.strip}>
            {assets.map(asset => <View key={asset.id} style={Detail.tile}>
              {asset.image_url ? <GuestImage uri={origin + asset.image_url} resizeMode="contain" accessibilityLabel={asset.name}
                style={[Detail.preview, group.kind === 'frame' && Detail.frame]} /> : group.kind === 'filter'
                ? <View style={Detail.colorSwatch} /> : <Text style={Studio.caption}>Chưa có ảnh mẫu</Text>}
              <Text style={Detail.tileText}>{asset.name}</Text>
              {!!asset.config?.slots?.length && <Text style={Studio.caption}>{asset.config.slots.length} ô ảnh</Text>}
            </View>)}
          </ScrollView>
        </View>;
      })}
    </>}
  </View>;
}

const Detail = StyleSheet.create({
  hero: { backgroundColor: '#174533', borderRadius: 22, overflow: 'hidden' },
  cover: { width: '100%', height: 164, backgroundColor: '#e6efe3' },
  heroText: { padding: 20, gap: 6 },
  heroMeta: { color: '#d9eee2', lineHeight: 21 },
  title: { color: 'white', fontSize: 29, fontWeight: '800', lineHeight: 35 },
  price: { color: '#b9e8c8', fontSize: 21, fontWeight: '800' },
  strip: { gap: 8 },
  tile: { width: 96, minHeight: 74, padding: 8, gap: 5, alignItems: 'center', borderRadius: 11, backgroundColor: '#f2f7f0' },
  preview: { width: 57, height: 57 },
  frame: { height: 84, width: 76 },
  colorSwatch: { height: 8, width: 27, borderRadius: 6, backgroundColor: '#9ebda7' },
  tileText: { color: '#224634', fontSize: 12, fontWeight: '700', textAlign: 'center' },
  card: { flexDirection: 'row', borderColor: '#d7e6da', backgroundColor: '#ffffff', borderWidth: 1, borderRadius: 19, overflow: 'hidden' },
  pressed: { backgroundColor: '#e7f4ea' },
  selected: { backgroundColor: '#e7f4ea', borderColor: '#176644' },
  thumbWrap: { width: 72, minHeight: 78, backgroundColor: '#e5f0e4' },
  thumb: StyleSheet.absoluteFill,
  content: { flex: 1, minWidth: 0, padding: 10, gap: 2 },
  groupTitle: { color: '#183f2e', fontWeight: '800', fontSize: 16 },
  cardPrice: { color: '#296f4e', fontWeight: '800', fontSize: 16 },
  action: { color: '#216549', marginTop: 3, fontWeight: '700' },
});
