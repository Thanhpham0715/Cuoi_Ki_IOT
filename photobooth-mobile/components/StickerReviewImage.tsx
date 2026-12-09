import { useEffect, useRef, useState, type PointerEvent } from 'react';
import { Platform, Pressable, Text, View } from 'react-native';
import { GuestImage } from '@/components/GuestImage';
import { api, ApiError, json, type PhotoStyle, type StickerAdjustment, type StickerPosition } from '@/src/api';
import { S, Studio } from '@/src/ui';

type Layer = StickerPosition & { key: string; image: string; width: number; height: number; has_face?: boolean };
type LayerSet = { width: number; height: number; layers: Layer[] };
type Props = {
  endpoint: string;
  origin: string;
  token: string;
  uri: string;
  fallbackUri: string;
  style: PhotoStyle;
  disabled?: boolean;
  live?: boolean;
  capturing?: boolean;
  onMove: (key: string, adjustment: StickerAdjustment) => void;
  onReset?: () => void;
};

function clamp(value: number, min = 0, max = 1) { return Math.max(min, Math.min(max, value)); }

function positionForLayer(layer: Layer, adjustment?: StickerAdjustment): StickerPosition {
  if (!adjustment) return layer;
  if ('x' in adjustment) return adjustment;
  return layer.has_face ? { x: layer.x + adjustment.dx, y: layer.y + adjustment.dy } : adjustment.fallback;
}

function DraggableSticker({ title, layer, adjustment, followFace, disabled, onMove, onDragChange }: {
  title: string; layer: Layer; adjustment?: StickerAdjustment; followFace?: boolean; disabled?: boolean;
  onMove: (adjustment: StickerAdjustment) => void;
  onDragChange: (active: boolean) => void;
}) {
  const drag = useRef<{ pointerId: number; x: number; y: number; width: number; height: number;
    position: StickerPosition; anchor: Layer } | null>(null);
  const [draft, setDraft] = useState<StickerPosition>();
  const [dragging, setDragging] = useState(false);
  const position = positionForLayer(layer, adjustment);
  const displayed = draft || position;

  function commit(position: StickerPosition, anchor: Layer) {
    onMove(followFace && anchor.has_face ? {
      dx: clamp(position.x - anchor.x, -4, 4),
      dy: clamp(position.y - anchor.y, -4, 4),
      fallback: position,
    } : position);
  }

  function start(event: PointerEvent<HTMLButtonElement>) {
    if (!event.isPrimary || event.button !== 0) return;
    const bounds = event.currentTarget.parentElement?.getBoundingClientRect();
    if (!bounds?.width || !bounds.height) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { pointerId: event.pointerId, x: event.clientX, y: event.clientY, width: bounds.width,
      height: bounds.height, position, anchor: layer };
    setDragging(true);
    onDragChange(true);
  }
  function at(event: PointerEvent<HTMLButtonElement>) {
    const start = drag.current;
    if (start?.pointerId !== event.pointerId) return;
    return { x: clamp(start.position.x + (event.clientX - start.x) / start.width),
      y: clamp(start.position.y + (event.clientY - start.y) / start.height) };
  }
  function stop(event: PointerEvent<HTMLButtonElement>) {
    const moved = at(event);
    if (!moved || !drag.current) return;
    const { position: initial, anchor } = drag.current;
    cancel(event);
    if (Math.abs(moved.x - initial.x) > 0.001 || Math.abs(moved.y - initial.y) > 0.001) commit(moved, anchor);
  }
  function cancel(event: PointerEvent<HTMLButtonElement>) {
    if (drag.current?.pointerId !== event.pointerId) return;
    drag.current = null;
    setDraft(undefined);
    setDragging(false);
    onDragChange(false);
  }
  return <button type="button" aria-label={title} disabled={disabled} onPointerDown={start}
    onPointerMove={event => { const moved = at(event); if (moved) setDraft(moved); }} onPointerUp={stop} onPointerCancel={cancel}
    onLostPointerCapture={cancel}
    onKeyDown={event => {
      const directions: Record<string, [number, number]> = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
      const direction = directions[event.key];
      if (!direction) return;
      event.preventDefault();
      commit({ x: clamp(position.x + direction[0] * 0.02), y: clamp(position.y + direction[1] * 0.02) }, layer);
    }} style={{ position: 'absolute', left: `${displayed.x * 100}%`, top: `${displayed.y * 100}%`,
      width: `${layer.width * 100}%`, height: `${layer.height * 100}%`, transform: 'translate(-50%, -50%)',
      minWidth: 24, minHeight: 24, padding: 0, border: dragging ? '1px dashed white' : '1px solid transparent',
      borderRadius: 3, background: 'transparent', touchAction: 'none', userSelect: 'none', WebkitTouchCallout: 'none',
      pointerEvents: 'auto', cursor: dragging ? 'grabbing' : 'grab',
      zIndex: dragging ? 1 : undefined }}>
    <img src={layer.image} alt="" draggable={false} style={{ display: 'block', width: '100%', height: '100%', objectFit: 'contain', pointerEvents: 'none' }} />
  </button>;
}

export function StickerReviewImage({ endpoint, origin, token, uri, fallbackUri, style, disabled, live, capturing, onMove, onReset }: Props) {
  const ids = JSON.stringify(style.face_overlay_ids);
  const [result, setResult] = useState<{ key: string; endpoint: string; data: LayerSet }>();
  const [failure, setFailure] = useState<{ key: string; message: string }>();
  const [attempt, setAttempt] = useState(0);
  const dragging = useRef(false);
  const positions = useRef(style.sticker_positions);
  const key = endpoint + ids;
  const data = !capturing && result?.key === key ? result.data : undefined;
  const error = !capturing && failure?.key === key ? failure.message : undefined;
  useEffect(() => { positions.current = style.sticker_positions; }, [style.sticker_positions]);

  useEffect(() => {
    dragging.current = false;
    if (Platform.OS !== 'web' || capturing || ids === '[]') return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let supported = true;
    async function load() {
      if (live && (document.hidden || dragging.current)) return;
      try {
        const value = await api<LayerSet>(endpoint, token, {
          ...json({ face_overlay_ids: JSON.parse(ids) }), signal: controller.signal,
        }, origin);
        if (controller.signal.aborted || dragging.current) return;
        if (!Array.isArray(value.layers) || !(value.width > 0 && value.height > 0)) {
          throw new Error('Server trả về dữ liệu sticker không hợp lệ.');
        }
        setResult(previous => {
          const retained = previous?.key === key ? previous.data.layers.filter(layer =>
            positions.current?.[layer.key] && !value.layers.some(next => next.key === layer.key))
            .map(layer => ({ ...layer, has_face: false })) : [];
          const layers = retained.length ? [...value.layers, ...retained] : value.layers;
          return { key, endpoint, data: { ...value, layers } };
        });
        setFailure(undefined);
      } catch (error) {
        if (controller.signal.aborted || dragging.current) return;
        const status = error instanceof ApiError ? error.status : undefined;
        supported = status !== 405;
        const message = status === 405 ? 'Web server đang chạy bản cũ. Khởi động lại web server để bật kéo thả.'
          : status === 401 ? 'Quyền truy cập phiên đã hết hạn.'
          : live && status === 404 ? 'Camera chưa gửi khung hình. Đang thử lại…'
          : error instanceof Error ? error.message : 'Không tải được lớp sticker.';
        setFailure({ key, message });
      }
    }
    function poll() {
      void load().finally(() => {
        if (live && supported && !controller.signal.aborted) timer = setTimeout(poll, 850);
      });
    }
    poll();
    return () => {
      controller.abort();
      if (timer) clearTimeout(timer);
    };
  }, [attempt, capturing, endpoint, ids, key, live, origin, token]);

  const refreshMs = live ? 220 : undefined;
  if (Platform.OS !== 'web') {
    return <>
      <GuestImage uri={fallbackUri} token={token} refreshMs={refreshMs} resizeMode="contain"
        accessibilityLabel={live ? 'Camera trực tiếp' : 'Ảnh chụp'} style={live ? Studio.liveMedia : Studio.media} />
      {!capturing && style.face_overlay_ids.length > 0 && <Text style={Studio.caption}>
        {live ? 'Nhìn thẳng vào camera để sticker bám theo khuôn mặt.' : 'Sticker tự căn theo khuôn mặt nhận diện được trong ảnh.'}
      </Text>}
    </>;
  }
  const dimensions = result?.endpoint === endpoint ? result.data : undefined;
  const ratio = dimensions ? dimensions.width / dimensions.height : 4 / 3;
  return <>
    <View style={{ width: '100%', maxWidth: (live ? 360 : 330) * ratio, aspectRatio: ratio, alignSelf: 'center',
      position: 'relative', overflow: 'hidden', borderRadius: 14, backgroundColor: '#eaf2ed' }}>
      <GuestImage uri={capturing || (error && !data) ? fallbackUri : uri} token={token} refreshMs={refreshMs} resizeMode="contain"
        accessibilityLabel={live ? 'Camera trực tiếp' : 'Ảnh chụp'} style={{ width: '100%', height: '100%' }} />
      <div style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }}>
        {data?.layers.map((layer, index) => <DraggableSticker key={layer.key} title={`Di chuyển sticker ${index + 1}`} layer={layer}
          adjustment={style.sticker_positions?.[layer.key]} followFace={live}
          onMove={adjustment => onMove(layer.key, adjustment)}
          onDragChange={active => { dragging.current = active; }} disabled={disabled} />)}
      </div>
    </View>
    {!!data?.layers.length && <Text style={Studio.caption}>Nhấn giữ và kéo sticker trên ảnh để chỉnh vị trí.</Text>}
    {!capturing && !data && style.face_overlay_ids.length > 0 && (error ? <View style={{ gap: 6 }}>
      <Text style={Studio.caption}>{error}</Text>
      <Pressable accessibilityRole="button" disabled={disabled} onPress={() => {
        setFailure(undefined);
        setAttempt(current => current + 1);
      }} style={[S.chip, { alignSelf: 'flex-start' }]}>
        <Text style={Studio.tileLabel}>Thử tải sticker lại</Text>
      </Pressable>
    </View> : <Text style={Studio.caption}>Đang tìm vị trí sticker…</Text>)}
    {onReset && !!data?.layers.length && !!Object.keys(style.sticker_positions || {}).length &&
      <Pressable accessibilityRole="button" disabled={disabled} onPress={onReset} style={[S.chip, { alignSelf: 'flex-start' }]}>
        <Text style={Studio.tileLabel}>Tự căn lại sticker</Text>
      </Pressable>}
  </>;
}
