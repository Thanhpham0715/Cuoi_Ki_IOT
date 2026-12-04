import { useEffect, useState } from 'react';
import { Image, Pressable, ScrollView, Text, View } from 'react-native';
import { GuestImage } from '@/components/GuestImage';
import type { Frame, Photo } from '@/src/api';
import { C, S } from '@/src/ui';

type Slot = { photo_id: string; effect_id: string; face_overlay_id: string | null };
export type Layout = { frame_id: string; slots: Slot[] };
export type Effect = { effect_id: string; name: string };
export type Overlay = { overlay_id: string | null; name: string };
type Props = {
  frames: Frame[]; photos: Photo[]; effects: Effect[]; overlays: Overlay[];
  defaultEffect: string; defaultOverlay?: string | null; saved?: Layout; token: string; busy: boolean;
  thumbnail: (id: string, effect?: string, overlay?: string | null) => string;
  frameUrl: (id: string) => string;
  overlayUrl: (id: string) => string;
  onPreview: (layout: Layout) => Promise<string>;
  onFinish: (layout: Layout) => void;
  onError: (error: unknown) => void;
};

function buildLayout(frame: Frame, photos: Photo[], effect: string, prior?: Layout, defaultOverlay?: string | null): Layout {
  const slots: Slot[] = [];
  for (let index = 0; index < frame.slots.length; index++) {
    const previous = prior?.slots[index];
    const unused = (photo: Photo) => !slots.some(slot => slot.photo_id === photo.photo_id);
    const photo = photos.find(photo => previous?.photo_id === photo.photo_id && unused(photo)) || photos.find(unused);
    if (photo) slots.push({
      photo_id: photo.photo_id,
      effect_id: previous?.effect_id || effect,
      face_overlay_id: previous ? previous.face_overlay_id : (defaultOverlay || null),
    });
  }
  return { frame_id: String(frame.frame_id), slots };
}

export function GuestLayoutEditor(props: Props) {
  const { photos, token, defaultEffect, saved, busy } = props;
  const frames = props.frames.filter(frame => frame.slots.length <= photos.length);
  const [layout, setLayout] = useState(() => saved || (frames[0] ? buildLayout(frames[0], photos, defaultEffect, undefined, props.defaultOverlay) : undefined));
  const [slotIndex, setSlotIndex] = useState(0);
  const [preview, setPreview] = useState<{ image: string; key: string }>();
  const [loading, setLoading] = useState(false);
  const key = JSON.stringify(layout);
  const visiblePreview = preview && preview.key === key ? preview.image : undefined;
  const slot = layout?.slots[slotIndex];
  const disabled = loading || busy;
  useEffect(() => {
    if (!layout && frames[0]) setLayout(buildLayout(frames[0], photos, defaultEffect, undefined, props.defaultOverlay));
  }, [layout, frames, photos, defaultEffect, props.defaultOverlay]);
  function updateSlot(change: Partial<Slot>) {
    if (!layout) return;
    setLayout({ ...layout, slots: layout.slots.map((entry, i) => i === slotIndex ? { ...entry, ...change } : entry) });
    setPreview(undefined);
  }
  function choosePhoto(photoId: string) {
    if (!layout || !slot || photoId === slot.photo_id) return;
    setLayout({ ...layout, slots: layout.slots.map((entry, i) => {
      if (i === slotIndex) return { ...entry, photo_id: photoId };
      if (entry.photo_id === photoId) return { ...entry, photo_id: slot.photo_id };
      return entry;
    }) });
    setPreview(undefined);
  }
  async function showPreview() {
    if (!layout || disabled) return;
    setLoading(true);
    props.onError(null);
    try { setPreview({ image: await props.onPreview(layout), key }); }
    catch (error) { props.onError(error); }
    finally { setLoading(false); }
  }
  const chip = (value: string, label: string, selected: boolean, action: () => void) =>
    <Pressable key={value} disabled={disabled} accessibilityState={{ selected }}
      onPress={action} style={{ ...S.chip, backgroundColor: selected ? C.green : C.pale }}>
      <Text style={{ color: selected ? 'white' : C.green }}>{label}</Text>
    </Pressable>;
  return <View style={S.card}>
    <Text style={{ ...S.text, fontWeight: '800', fontSize: 19 }}>Thiết kế photobook</Text>
    <Text style={S.sub}>Chọn khung và chỉnh riêng ảnh, filter, sticker cho từng ô.</Text>
    {!frames.length && <Text style={S.sub}>Chưa có khung phù hợp với số ảnh đã chụp. Kiểm tra catalog khung trên Server.</Text>}
    {!props.effects.length && <Text style={S.sub}>Không tải được danh sách filter từ Server.</Text>}
    <ScrollView horizontal contentContainerStyle={{ gap: 8 }}>
      {frames.map(frame => <Pressable key={frame.frame_id} disabled={disabled} onPress={() => {
        setLayout(buildLayout(frame, photos, defaultEffect, layout, props.defaultOverlay));
        setSlotIndex(0);
        setPreview(undefined);
      }} style={{ ...S.card, width: 128, borderColor: layout?.frame_id === String(frame.frame_id) ? C.green : C.line }}>
        <GuestImage uri={props.frameUrl(String(frame.frame_id))} token={token} resizeMode="contain" style={{ width: '100%', height: 94 }} />
        <Text style={S.text}>{frame.name}</Text><Text style={S.sub}>{frame.slots.length} ô</Text>
      </Pressable>)}
    </ScrollView>
    {slot && <>
      <ScrollView horizontal contentContainerStyle={{ gap: 8 }}>
        {layout?.slots.map((entry, index) => chip(String(index),
          'Ô ' + (index + 1) + ' · Ảnh ' + photos.find(photo => photo.photo_id === entry.photo_id)?.sequence_number,
          slotIndex === index, () => setSlotIndex(index)))}
      </ScrollView>
      <ScrollView horizontal contentContainerStyle={{ gap: 8 }}>
        {photos.map(photo => <Pressable key={photo.photo_id} disabled={disabled} onPress={() => choosePhoto(photo.photo_id)}
          style={{ padding: 4, borderWidth: 2, borderRadius: 10, borderColor: slot.photo_id === photo.photo_id ? C.green : C.line }}>
          <GuestImage uri={props.thumbnail(photo.photo_id)} token={token} style={{ width: 64, height: 64 }} />
          <Text style={S.sub}>Ảnh {photo.sequence_number}</Text>
        </Pressable>)}
      </ScrollView>
      <GuestImage uri={props.thumbnail(slot.photo_id, slot.effect_id, slot.face_overlay_id)} token={token} resizeMode="contain" style={{ width: '100%', height: 230 }} />
      <Text style={S.text}>Filter cho ô {slotIndex + 1}</Text>
      <ScrollView horizontal contentContainerStyle={{ gap: 8 }}>
        {props.effects.map(effect => chip(effect.effect_id, effect.name, slot.effect_id === effect.effect_id,
          () => updateSlot({ effect_id: effect.effect_id })))}
      </ScrollView>
      {!!props.overlays.length && <>
        <Text style={S.text}>Sticker cho ô {slotIndex + 1}</Text>
        <ScrollView horizontal contentContainerStyle={{ gap: 8 }}>
          {[{ overlay_id: null, name: 'Không dùng' }, ...props.overlays].map(overlay =>
            <Pressable key={overlay.overlay_id || 'none'} disabled={disabled}
              onPress={() => updateSlot({ face_overlay_id: overlay.overlay_id })}
              style={{ ...S.card, width: 100, padding: 8, alignItems: 'center',
                borderColor: slot.face_overlay_id === overlay.overlay_id ? C.green : C.line }}>
              {overlay.overlay_id
                ? <GuestImage uri={props.overlayUrl(overlay.overlay_id)} token={token} resizeMode="contain" style={{ width: 54, height: 54 }} />
                : <View style={{ height: 54, justifyContent: 'center' }}><Text style={S.sub}>—</Text></View>}
              <Text style={S.sub}>{overlay.name}</Text>
            </Pressable>)}
        </ScrollView>
        <Text style={S.sub}>Sticker sẽ bám vào khuôn mặt nếu nhận diện được.</Text>
      </>}
    </>}
    {visiblePreview && <Image source={{ uri: visiblePreview }} resizeMode="contain" style={{ width: '100%', height: 320 }} />}
    <Pressable disabled={disabled || !layout} onPress={showPreview} style={{ ...S.button, opacity: disabled || !layout ? 0.55 : 1 }}>
      <Text style={S.buttonText}>{loading ? 'Đang tạo bản xem trước…' : 'Xem trước photobook'}</Text>
    </Pressable>
    {!!visiblePreview && !!layout && <Pressable disabled={disabled} onPress={() => props.onFinish(layout)} style={S.button}>
      <Text style={S.buttonText}>Hoàn tất và tạo ảnh</Text>
    </Pressable>}
  </View>;
}
