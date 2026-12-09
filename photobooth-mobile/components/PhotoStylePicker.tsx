import { useState } from 'react';
import { Pressable, ScrollView, Text, View } from 'react-native';
import { GuestImage } from '@/components/GuestImage';
import type { PhotoStyle } from '@/src/api';
import { Studio } from '@/src/ui';

export type Effect = { effect_id: string; name: string };
export type Overlay = { overlay_id: string; name: string; effect_type_id?: string | null };

type Props = {
  style: PhotoStyle;
  effects: Effect[];
  overlays: Overlay[];
  disabled?: boolean;
  stickersAvailable: boolean;
  token: string;
  overlayUrl: (id: string) => string;
  onChange: (style: PhotoStyle) => void;
};

export function PhotoStylePicker({ style, effects, overlays, disabled, stickersAvailable, token, overlayUrl, onChange }: Props) {
  const [tab, setTab] = useState<'effects' | 'stickers'>('effects');
  const showStickers = overlays.length > 0 && (!effects.length || tab === 'stickers');
  const tabs = [{ id: 'effects', title: 'Filter màu' }, { id: 'stickers', title: 'Sticker' }] as const;
  if (!(effects.length || overlays.length)) return null;

  return <View style={{ gap: 10 }}>
    {effects.length > 0 && overlays.length > 0 && <View style={Studio.tabs}>
      {tabs.map(item => <Pressable key={item.id} onPress={() => setTab(item.id)} accessibilityRole="button"
        accessibilityState={{ selected: tab === item.id }} style={[Studio.tab, tab === item.id && Studio.tabSelected]}>
        <Text style={[Studio.tabText, tab === item.id && Studio.tabSelectedText]}>{item.title}</Text>
      </Pressable>)}
    </View>}
    {!showStickers ? <ScrollView horizontal contentContainerStyle={{ gap: 8, paddingVertical: 2 }}>
        {effects.map(effect => {
          const selected = style.effect_id === effect.effect_id;
          return <Pressable key={effect.effect_id} disabled={disabled} accessibilityState={{ selected }}
            onPress={() => onChange({ ...style, effect_id: effect.effect_id })}
            style={[Studio.tile, selected && Studio.tileSelected, { minHeight: 40, paddingHorizontal: 12, justifyContent: 'center' }]}>
            <Text style={Studio.tileLabel}>{effect.name}</Text>
          </Pressable>;
        })}
      </ScrollView> : <>
      <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' }}>
        <Text style={[Studio.caption, { flex: 1 }]}>{!stickersAvailable ? 'AI nhận diện khuôn mặt chưa sẵn sàng. Bạn vẫn có thể xem hình sticker.'
          : style.face_overlay_ids.length ? `Đã chọn ${style.face_overlay_ids.length} sticker` : 'Có thể chọn nhiều sticker'}</Text>
        {style.face_overlay_ids.length > 0 && <Pressable disabled={disabled} onPress={() => onChange({ ...style, face_overlay_ids: [] })}>
          <Text style={Studio.tileLabel}>Bỏ tất cả</Text>
        </Pressable>}
      </View>
      <ScrollView horizontal contentContainerStyle={{ gap: 8, paddingVertical: 2 }}>
        {overlays.map(overlay => {
          const id = overlay.overlay_id;
          const selected = style.face_overlay_ids.includes(id);
          const sameType = overlay.effect_type_id && overlays.find(item => item.effect_type_id === overlay.effect_type_id
            && style.face_overlay_ids.includes(item.overlay_id))?.overlay_id;
          return <Pressable key={id} disabled={disabled || !stickersAvailable || (!selected && !sameType && style.face_overlay_ids.length >= 12)}
            accessibilityRole="button" accessibilityLabel={overlay.name} accessibilityState={{ selected }}
            onPress={() => onChange({ ...style, face_overlay_ids: selected
              ? style.face_overlay_ids.filter(item => item !== id)
              : [...style.face_overlay_ids.filter(item => item !== sameType), id] })}
            style={[Studio.tile, selected && Studio.tileSelected, { width: 104, padding: 8, alignItems: 'center' }]}>
            <GuestImage uri={overlayUrl(id)} token={token} resizeMode="contain" accessibilityLabel={`Hình sticker ${overlay.name}`}
              style={{ width: 72, height: 62, backgroundColor: '#edf4ef', borderRadius: 8 }} />
            <Text style={[Studio.tileLabel, { textAlign: 'center' }]}>{overlay.name}</Text>
            {selected && <Text style={Studio.caption}>Đã chọn</Text>}
          </Pressable>;
        })}
      </ScrollView>
    </>}
  </View>;
}
