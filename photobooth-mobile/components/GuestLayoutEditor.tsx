import { useState } from 'react';
import { Pressable, ScrollView, Text, View, type DimensionValue } from 'react-native';
import { GuestImage } from '@/components/GuestImage';
import type { Frame, Photo, PhotoStyle } from '@/src/api';
import { S, Studio } from '@/src/ui';

type Slot = PhotoStyle & { photo_id: string; face_overlay_id?: string | null };
export type Layout = { frame_id: string; slots: Slot[] };
type Props = {
  frames: Frame[]; photos: Photo[]; defaultEffect: string; defaultOverlay?: string | null;
  saved?: Layout; token: string; busy: boolean;
  thumbnail: (id: string, style?: PhotoStyle | null) => string;
  frameUrl: (id: string) => string;
  onPreview: (layout: Layout) => Promise<string>;
  onFinish: (layout: Layout) => void;
  onError: (error: unknown) => void;
};

function percent(value: number, total: number): DimensionValue { return `${value / total * 100}%`; }

export function GuestLayoutEditor(props: Props) {
  const { photos, token, saved, busy } = props;
  const frames = props.frames.filter(frame => frame.slots.length <= photos.length);
  const [frameId, setFrameId] = useState(saved?.frame_id || '');
  const [assignments, setAssignments] = useState<(string | null)[]>(() => saved?.slots.map(slot => slot.photo_id) || []);
  const [activeSlot, setActiveSlot] = useState(0);
  const [step, setStep] = useState<'frame' | 'photos' | 'preview'>('frame');
  const [preview, setPreview] = useState<{ image: string; layout: Layout }>();
  const [loading, setLoading] = useState(false);
  const frame = frames.find(item => String(item.frame_id) === frameId);
  const disabled = loading || busy;
  const filled = assignments.filter(Boolean).length;
  const complete = !!frame && filled === frame.slots.length;

  function styleFor(photo: Photo): PhotoStyle {
    if (photo.style) return photo.style;
    const previous = saved?.slots.find(slot => slot.photo_id === photo.photo_id);
    if (previous) return { ...previous, face_overlay_ids: previous.face_overlay_ids?.length
      ? previous.face_overlay_ids : (previous.face_overlay_id ? [previous.face_overlay_id] : []) };
    return { effect_id: props.defaultEffect, face_overlay_ids: props.defaultOverlay ? [props.defaultOverlay] : [] };
  }

  function selectFrame(item: Frame) {
    const next = item.slots.map((_, index) => assignments[index] || null);
    setFrameId(String(item.frame_id));
    setAssignments(next);
    setActiveSlot(Math.max(0, next.indexOf(null)));
    setPreview(undefined);
    setStep('photos');
  }

  function choosePhoto(id: string) {
    if (assignments[activeSlot] === id) return;
    const next = [...assignments];
    const previous = next.indexOf(id);
    if (previous !== -1) next[previous] = next[activeSlot];
    next[activeSlot] = id;
    setAssignments(next);
    setPreview(undefined);
    const nextEmpty = next.findIndex((entry, index) => index > activeSlot && !entry);
    if (nextEmpty !== -1) setActiveSlot(nextEmpty);
    else if (next.includes(null)) setActiveSlot(next.indexOf(null));
  }

  async function showPreview() {
    if (!complete || disabled) return;
    if (preview) { setStep('preview'); return; }
    const chosen = assignments.map(id => photos.find(photo => photo.photo_id === id));
    if (chosen.some(photo => !photo)) return;
    const layout = { frame_id: frameId, slots: chosen.flatMap(photo => photo ? [{ ...styleFor(photo), photo_id: photo.photo_id }] : []) };
    setLoading(true);
    props.onError(null);
    try {
      setPreview({ image: await props.onPreview(layout), layout });
      setStep('preview');
    } catch (error) { props.onError(error); }
    finally { setLoading(false); }
  }

  if (step === 'preview' && preview) return <View style={Studio.section}>
    <Text style={Studio.heading}>Xem trước photobook</Text>
    <View style={Studio.panel}>
      <GuestImage uri={preview.image} resizeMode="contain" accessibilityLabel="Photobook đã ghép"
        style={[Studio.media, { height: 320 }]} />
    </View>
    <View style={Studio.actions}>
      <Pressable disabled={disabled} onPress={() => setStep('photos')} style={[S.button, S.secondary, { flex: 1 }]}>
        <Text style={[S.buttonText, S.secondaryText]}>Đổi ảnh</Text>
      </Pressable>
      <Pressable disabled={disabled} onPress={() => props.onFinish(preview.layout)} style={[S.button, Studio.primary, { flex: 1 }, disabled && Studio.disabled]}>
        <Text style={S.buttonText}>{busy ? 'Đang lưu…' : 'Lưu photobook'}</Text>
      </Pressable>
    </View>
  </View>;

  if (step === 'frame' || !frame) return <View style={Studio.section}>
    <Text style={Studio.heading}>Chọn khung photobook</Text>
    <View style={Studio.panel}>
      {!frames.length && <Text style={Studio.caption}>Chưa có khung phù hợp với số ảnh đã chụp.</Text>}
      <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
        {frames.map(item => <Pressable key={item.frame_id} disabled={disabled} onPress={() => selectFrame(item)}
          accessibilityRole="button" accessibilityState={{ selected: String(item.frame_id) === frameId }}
          style={[Studio.tile, String(item.frame_id) === frameId && Studio.tileSelected, { flexBasis: '44%', flexGrow: 1, padding: 8 }]}>
          <GuestImage uri={props.frameUrl(String(item.frame_id))} token={token} resizeMode="contain" style={{ width: '100%', height: 116 }} />
          <Text style={Studio.tileLabel}>{item.name}</Text><Text style={{ ...Studio.caption, textAlign: 'center' }}>{item.slots.length} ô ảnh</Text>
        </Pressable>)}
      </View>
    </View>
  </View>;

  const ratio = frame.width / frame.height;
  return <View style={Studio.section}>
    <View style={{ flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
      <Text style={Studio.heading}>Đặt ảnh vào khung</Text>
      <Pressable disabled={disabled} onPress={() => setStep('frame')} style={[S.chip, S.secondary]}>
        <Text style={Studio.tileLabel}>Đổi khung</Text>
      </Pressable>
    </View>
    <View style={Studio.panel}>
      <Text style={Studio.caption}>{filled}/{frame.slots.length} ô đã có ảnh. Chạm một ô trên khung, rồi chọn ảnh bên dưới.</Text>
      <View style={{ width: '100%', maxWidth: 306 * ratio, aspectRatio: ratio, alignSelf: 'center',
        position: 'relative', backgroundColor: '#dfeae3', overflow: 'hidden', borderRadius: 8 }}>
        <View pointerEvents="none" style={{ position: 'absolute', top: 0, right: 0, bottom: 0, left: 0 }}>
          <GuestImage uri={props.frameUrl(frameId)} token={token} style={{ width: '100%', height: '100%' }} />
        </View>
        {frame.slots.map(([x, y, width, height], index) => {
          const photo = photos.find(item => item.photo_id === assignments[index]);
          const selected = activeSlot === index;
          return <Pressable key={index} disabled={disabled} onPress={() => setActiveSlot(index)}
            accessibilityRole="button" accessibilityLabel={`Ô ${index + 1}`} accessibilityState={{ selected }}
            style={{ position: 'absolute', left: percent(x, frame.width), top: percent(y, frame.height),
              width: percent(width, frame.width), height: percent(height, frame.height), overflow: 'hidden',
              borderWidth: selected ? 2 : 1, borderColor: selected ? '#147844' : '#a3b9ab',
              backgroundColor: selected ? '#ceeddb' : '#eef4ef', alignItems: 'center', justifyContent: 'center' }}>
            {photo ? <GuestImage uri={props.thumbnail(photo.photo_id, styleFor(photo))} token={token}
              resizeMode="cover" style={{ width: '100%', height: '100%' }} /> : <Text style={Studio.tileLabel}>Ô {index + 1}</Text>}
            {selected && photo && <Text style={{ ...Studio.tileLabel, position: 'absolute', bottom: 2, paddingHorizontal: 3, backgroundColor: '#eaf6ee' }}>Ô {index + 1}</Text>}
          </Pressable>;
        })}
      </View>
      <Text style={Studio.caption}>Chọn ảnh cho ô {activeSlot + 1}.</Text>
      <ScrollView horizontal contentContainerStyle={{ gap: 8 }}>
        {photos.map(photo => {
          const used = assignments.indexOf(photo.photo_id);
          return <Pressable key={photo.photo_id} disabled={disabled} onPress={() => choosePhoto(photo.photo_id)}
            accessibilityRole="button" accessibilityState={{ selected: used === activeSlot }}
            style={[Studio.tile, used === activeSlot && Studio.tileSelected]}>
            <GuestImage uri={props.thumbnail(photo.photo_id, styleFor(photo))} token={token} style={{ width: 64, height: 60, borderRadius: 8 }} />
            <Text style={Studio.tileLabel}>{used >= 0 ? `Ô ${used + 1}` : `Ảnh ${photo.sequence_number}`}</Text>
          </Pressable>;
        })}
      </ScrollView>
    </View>
    <Pressable disabled={disabled || !complete} onPress={showPreview}
      style={[S.button, Studio.primary, (disabled || !complete) && Studio.disabled]}>
      <Text style={S.buttonText}>{loading ? 'Đang ghép bản xem trước…' : 'Xem trước photobook'}</Text>
    </Pressable>
  </View>;
}
