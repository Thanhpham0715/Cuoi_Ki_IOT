import { useLocalSearchParams, useRouter } from 'expo-router';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ActivityIndicator, Alert, Linking, Platform, Pressable, ScrollView, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import * as FileSystem from 'expo-file-system/legacy';
import * as Sharing from 'expo-sharing';
import { api, ApiError, API_URL, Booking, Frame, guestPath, json, parseGuestQr, Photo, PhotoStyle, photoStyleQuery } from '@/src/api';
import { readGuests, saveGuest } from '@/src/guestStore';
import { C, S, Studio } from '@/src/ui';
import { GuestImage } from '@/components/GuestImage';
import { GuestLayoutEditor, type Layout } from '@/components/GuestLayoutEditor';
import { PhotoStylePicker, type Effect, type Overlay } from '@/components/PhotoStylePicker';
import { StickerReviewImage } from '@/components/StickerReviewImage';
import { PackagePicker, type CapturePackage } from '@/components/PackagePicker';

const label: Record<string, string> = {
  created: 'Chọn gói để bắt đầu', payment_pending: 'Đang chờ thanh toán', paid_pending_admin: 'Đã gửi yêu cầu chụp',
  ready_to_capture: 'Đã thanh toán · sẵn sàng chụp', capturing: 'Đang chụp', capture_review: 'Xem lại ảnh', editing: 'Chọn ảnh và thiết kế khung',
  rendering: 'Đang tạo photobook', completed: 'Ảnh đã sẵn sàng', payment_rejected: 'Thanh toán chưa hoàn tất',
  cancelled: 'Phiên đã hủy', expired: 'Phiên đã hết hạn', capture_failed: 'Chụp ảnh gặp lỗi', render_failed: 'Tạo photobook gặp lỗi',
};
const display = (item: any) => item?.name || item?.label || item?.id || item?.effect_id || item?.frame_id || item?.overlay_id || 'Mục';
const formatMoney = (n: number, currency = 'VND') => new Intl.NumberFormat('vi-VN', { style: 'currency', currency }).format(n);
type Redeemed = { booking_id: string; access_token: string };
const originalStyle: PhotoStyle = { effect_id: 'original', face_overlay_ids: [] };

function CaptureCountdown({ deadline, shot, total }: { deadline: number | null; shot: number; total: number }) {
  const [remaining, setRemaining] = useState(0);
  useEffect(() => {
    if (deadline === null) return;
    const update = () => {
      const seconds = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
      setRemaining(seconds);
    };
    update();
    const timer = setInterval(update, 100);
    return () => clearInterval(timer);
  }, [deadline]);
  if (deadline === null || remaining === 0) return null;
  return <View pointerEvents="none" style={Studio.countdownLayer}>
    <View style={Studio.countdownBadge}>
      <Text style={Studio.countdownNumber}>{remaining}</Text>
      <Text style={Studio.countdownLabel}>Ảnh {shot}/{total}</Text>
    </View>
  </View>;
}

async function qrAsPng(image: Blob): Promise<Blob> {
  if (image.type.split(';', 1)[0] !== 'image/svg+xml') return image;
  const source = URL.createObjectURL(image);
  try {
    const svg = new window.Image();
    svg.src = source;
    await svg.decode();
    const canvas = document.createElement('canvas');
    canvas.width = svg.naturalWidth;
    canvas.height = svg.naturalHeight;
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('Không thể chuyển ảnh QR sang PNG.');
    ctx.drawImage(svg, 0, 0);
    return await new Promise<Blob>((resolve, reject) => canvas.toBlob(blob => {
      if (blob) resolve(blob);
      else reject(new Error('Không thể chuyển ảnh QR sang PNG.'));
    }, 'image/png'));
  } finally {
    URL.revokeObjectURL(source);
  }
}

export default function GuestSessionScreen() {
  const params = useLocalSearchParams<{ code?: string; bookingId?: string; api?: string }>();
  const router = useRouter();
  const { code, origin: qrOrigin } = useMemo(
    () => parseGuestQr(String(params.code || ''), params.api), [params.code, params.api],
  );
  const [origin, setOrigin] = useState(qrOrigin);
  const [retry, setRetry] = useState(0);
  const redemption = useRef<{ key: string; result: Promise<Redeemed> } | null>(null);
  function request<T>(path: string, access?: string, init?: RequestInit) {
    return api<T>(path, access, init, origin);
  }
  const [bookingId, setBookingId] = useState(String(params.bookingId || ''));
  const [token, setToken] = useState(''); const [booking, setBooking] = useState<Booking | null>(null);
  const [captureDeadline, setCaptureDeadline] = useState<number | null>(null);
  const [packages, setPackages] = useState<CapturePackage[] | null>(null); const [payment, setPayment] = useState<any>(null);
  const [packageError, setPackageError] = useState('');
  const [packageRetry, setPackageRetry] = useState(0);
  const [selectedPackage, setSelectedPackage] = useState<CapturePackage | null>(null);
  const [photos, setPhotos] = useState<Photo[]>([]); const [frames, setFrames] = useState<Frame[]>([]);
  const [captureStyle, setCaptureStyle] = useState<PhotoStyle>();
  const [reviewPhotoId, setReviewPhotoId] = useState<string>();
  const [reviewChanges, setReviewChanges] = useState<Record<string, PhotoStyle>>({});
  const [editor, setEditor] = useState<{ effects: Effect[]; overlays: Overlay[]; stickersAvailable: boolean; defaultEffect: string; defaultOverlay?: string | null; saved?: Layout }>();
  const [deliverable, setDeliverable] = useState<any>(null);
  const loadedStage = useRef('');
  const latestRefresh = useRef(0);
  const [busy, setBusy] = useState(false); const [error, setError] = useState('');

  const refresh = useCallback(async (id = bookingId, access = token, serverOrigin = origin) => {
    if (!id || !access) return;
    const requestNumber = ++latestRefresh.current;
    try {
      const requestedAt = Date.now();
      const current = await api<Booking>(guestPath(id), access, { cache: 'no-store' }, serverOrigin);
      const respondedAt = Date.now();
      if (requestNumber !== latestRefresh.current) return;
      const sequence = current.capture_sequence;
      // Estimate the local time of the server sample using the request midpoint.
      const deadline = current.status === 'capturing' && sequence?.status === 'countdown' && sequence.next_shot_at
        ? (current.server_time != null
          ? (requestedAt + respondedAt) / 2 + (sequence.next_shot_at - current.server_time) * 1000
          : sequence.next_shot_at * 1000)
        : null;
      const key = id + ':' + current.status;
      if (current.status === 'payment_pending') {
        const pendingPayment = await api(guestPath(id, '/payment'), access, undefined, serverOrigin);
        if (requestNumber !== latestRefresh.current) return;
        setPayment(pendingPayment);
      }
      if (loadedStage.current !== key) {
        if (['created', 'paid_pending_admin', 'payment_rejected'].includes(current.status)) {
          setPayment(await api(guestPath(id, '/payment'), access, undefined, serverOrigin));
        }
        if (['ready_to_capture', 'capture_review', 'editing'].includes(current.status)) {
          const options = await api<any>(guestPath(id, '/photo-layout/options'), access, undefined, serverOrigin);
          if (requestNumber !== latestRefresh.current) return;
          setFrames(options.frame_templates || []);
          setEditor({
            effects: options.effects || [],
            overlays: options.face_overlays || [],
            stickersAvailable: options.face_overlay_model_available === true,
            defaultEffect: options.default_effect_id || 'original',
            defaultOverlay: options.face_overlay_model_available ? options.default_overlay_id : null,
            saved: options.photo_layout,
          });
          if (current.status !== 'ready_to_capture') {
            const pictures = await api<Photo[]>(guestPath(id, '/photos'), access, undefined, serverOrigin);
            if (requestNumber !== latestRefresh.current) return;
            setPhotos(pictures);
          }
        }
        if (current.status === 'completed') {
          setDeliverable(await api(guestPath(id, '/deliverable'), access, undefined, serverOrigin));
        }
        loadedStage.current = key;
      }
      if (requestNumber !== latestRefresh.current) return;
      setCaptureDeadline(deadline);
      setBooking(current);
      setError('');
    } catch (err) {
      if (requestNumber === latestRefresh.current) setError(err instanceof Error ? err.message : 'Không tải được phiên');
    }
  }, [bookingId, token, origin]);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        setError('');
        let id = String(params.bookingId || '');
        let access = '';
        let serverOrigin = qrOrigin;
        if (code) {
          if (code !== '0' && !/^[A-Za-z0-9_-]{32,128}$/.test(code)) throw new Error('Mã QR phiên không hợp lệ.');
          const key = qrOrigin + '/' + code;
          if (redemption.current?.key !== key) {
            const result = api<Redeemed>('/api/v1/guest/redeem', undefined, json({ code }), qrOrigin)
              .catch(error => {
                if (redemption.current?.key === key) redemption.current = null;
                throw error;
              });
            redemption.current = { key, result };
          }
          const redeemed = await redemption.current.result;
          if (!alive) return;
          id = redeemed.booking_id;
          access = redeemed.access_token;
          try {
            await saveGuest({ bookingId: id, token: access, savedAt: Date.now(), origin: qrOrigin });
            if (alive && Platform.OS === 'web') {
              // Reloading the page should resume the saved session instead of consuming the QR again.
              window.history.replaceState(window.history.state, '', '/guest?bookingId=' + encodeURIComponent(id));
            }
          } catch {
            // The live session still works if device storage is full or unavailable.
          }
        } else if (id) {
          const saved = (await readGuests()).find(item => item.bookingId === id);
          access = saved?.token || '';
          serverOrigin = saved?.origin || API_URL;
        }
        if (!alive) return;
        if (id && access) {
          setBookingId(id);
          setToken(access);
          setOrigin(serverOrigin);
          await refresh(id, access, serverOrigin);
        }
        else if (id) throw new Error('Không tìm thấy quyền truy cập đã lưu cho phiên này. Quét lại QR tại kiosk.');
      } catch (err) { if (alive) setError(err instanceof Error ? err.message : 'QR không hợp lệ hoặc đã được sử dụng'); }
    })();
    return () => { alive = false; };
  }, [code, params.bookingId, qrOrigin, retry]);

  useEffect(() => {
    if (!bookingId || !token || !booking || !['created', 'payment_pending', 'paid_pending_admin', 'ready_to_capture', 'capturing', 'capture_review', 'editing', 'rendering', 'capture_failed', 'render_failed'].includes(booking.status)) return;
    const delay = booking.status === 'capturing' ? 350 : booking.status === 'ready_to_capture' ? 750 : 2500;
    let stopped = false;
    let timer = setTimeout(poll, delay);
    async function poll() {
      await refresh();
      if (!stopped) timer = setTimeout(poll, delay);
    }
    return () => { stopped = true; clearTimeout(timer); };
  }, [bookingId, token, booking?.status, refresh]);

  const act = async (fn: () => Promise<any>) => {
    if (busy) return;
    setBusy(true); setError('');
    try { await fn(); await refresh(); }
    catch (err) { setError(err instanceof Error ? err.message : 'Thao tác thất bại'); }
    finally { setBusy(false); }
  };

  const loadPackages = useCallback(() =>
    api<CapturePackage[]>(guestPath(bookingId, '/payment-packages'), token, undefined, origin), [bookingId, token, origin]);

  function confirmPackage(item: CapturePackage) {
    return act(async () => {
      try {
        await request(guestPath(bookingId, '/payment-intent'), token,
          json({ package_id: item.id, package_revision: item.revision }));
      } catch (error) {
        if (error instanceof ApiError && error.status === 409) {
          setSelectedPackage(null);
          setPackageRetry(value => value + 1);
        }
        throw error;
      }
    });
  }
  const thumbnail = (id: string, style?: PhotoStyle | null) => origin + guestPath(bookingId,
    '/photos/' + encodeURIComponent(id) + '/preview?' + photoStyleQuery(style || photos.find(photo => photo.photo_id === id)?.style || originalStyle));
  const overlayUrl = (id: string) => origin + guestPath(bookingId, '/face-overlays/' + encodeURIComponent(id));
  const defaultStyle = editor ? { effect_id: editor.defaultEffect,
    face_overlay_ids: editor.defaultOverlay ? [editor.defaultOverlay] : [] } : originalStyle;
  const selectedStyle = captureStyle || defaultStyle;
  const cameraStyle: PhotoStyle = booking?.status === 'capturing' ? booking.capture_sequence?.style || selectedStyle : selectedStyle;
  const cameraQuery = photoStyleQuery(cameraStyle);
  const [previewQuery, setPreviewQuery] = useState(cameraQuery);
  useEffect(() => {
    const timer = setTimeout(() => setPreviewQuery(cameraQuery), 120);
    return () => clearTimeout(timer);
  }, [cameraQuery]);
  useEffect(() => {
    setCaptureStyle(undefined);
    setReviewChanges({});
    setReviewPhotoId(undefined);
  }, [bookingId]);
  const cameraUri = origin + guestPath(bookingId, '/camera?' + previewQuery);
  const cameraBaseQuery = new URLSearchParams(previewQuery);
  cameraBaseQuery.delete('overlay_ids');
  cameraBaseQuery.delete('positions');
  const cameraBaseUri = origin + guestPath(bookingId, '/camera?' + cameraBaseQuery.toString());
  const reviewPhoto = photos.find(photo => photo.photo_id === reviewPhotoId) || photos[0];
  const reviewStyle = reviewPhoto && (reviewChanges[reviewPhoto.photo_id] || reviewPhoto.style || originalStyle);
  const hasReviewChanges = photos.some(photo => Boolean(reviewChanges[photo.photo_id]));

  function updateReviewStyle(update: (style: PhotoStyle) => PhotoStyle) {
    if (!reviewPhoto || !reviewStyle) return;
    const id = reviewPhoto.photo_id;
    setReviewChanges(current => ({ ...current, [id]: update(current[id] || reviewStyle) }));
  }

  async function saveReviewChanges() {
    for (const photo of photos) {
      const style = reviewChanges[photo.photo_id];
      if (!style) continue;
      const saved = await request<PhotoStyle>(guestPath(bookingId, '/photos/' + encodeURIComponent(photo.photo_id) + '/style'),
        token, { ...json(style), method: 'PUT' });
      setPhotos(current => current.map(item => item.photo_id === photo.photo_id ? { ...item, style: saved } : item));
      setReviewChanges(current => {
        const next = { ...current };
        delete next[photo.photo_id];
        return next;
      });
    }
  }

  const downloadFile = async (endpoint: string, filename: string, paymentQr = false) => {
    const path = guestPath(bookingId, endpoint);
    if (Platform.OS === 'web') {
      const response = await fetch(`${origin}${path}`, { headers: { Authorization: `Bearer ${token}` } });
      if (!response.ok) {
        const failure = await response.json().catch(() => null);
        const detail = failure?.detail;
        throw new Error(typeof detail === 'string' && detail !== 'Not Found' ? detail : 'Không tải được file.');
      }
      const file = await response.blob();
      const url = URL.createObjectURL(paymentQr ? await qrAsPng(file) : file);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = filename;
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      return;
    }
    const target = `${FileSystem.cacheDirectory || ''}${filename}`;
    const result = await FileSystem.downloadAsync(`${origin}${path}`, target, { headers: { Authorization: `Bearer ${token}` } });
    if (result.status < 200 || result.status >= 300) throw new Error('Không tải được file. Có thể phiên đã hết hạn.');
    const contentType = Object.entries(result.headers).find(([name]) => name.toLowerCase() === 'content-type')?.[1]?.split(';', 1)[0];
    let fileUri = result.uri;
    if (paymentQr && contentType === 'image/svg+xml') {
      fileUri = target.replace(/\.png$/, '.svg');
      await FileSystem.deleteAsync(fileUri, { idempotent: true });
      await FileSystem.moveAsync({ from: result.uri, to: fileUri });
    }
    if (await Sharing.isAvailableAsync()) await Sharing.shareAsync(fileUri, { mimeType: contentType || (paymentQr ? 'image/png' : 'image/jpeg'), dialogTitle: 'Lưu ảnh Photobooth' });
    else Alert.alert('Đã tải file', fileUri);
  };

  const content = () => {
    if (!booking) return <View style={S.card}><Text style={{ ...S.text, fontWeight: '800' }}>{code ? 'Đang kết nối phiên…' : 'Phiên guest'}</Text><Text style={S.sub}>{error || 'Đang tải trạng thái từ Server.'}</Text>{!code && !bookingId && <Pressable onPress={() => router.replace('/scan')} style={S.button}><Text style={S.buttonText}>Quét QR</Text></Pressable>}</View>;
    switch (booking.status) {
      case 'created': case 'payment_pending': case 'paid_pending_admin':
        return <View style={S.card}>{payment && <Text style={{ ...S.text, fontWeight: '800', fontSize: 18 }}>
          {booking.status === 'paid_pending_admin' ? 'Yêu cầu chụp' : 'Thanh toán phiên chụp'}</Text>}
          {!payment && <PackagePicker origin={origin} packages={packages} shown={selectedPackage} busy={busy}
            error={packageError} onRetry={() => setPackageRetry(value => value + 1)}
            onView={setSelectedPackage} onConfirm={confirmPackage} />}
          {payment && <View style={{ backgroundColor: C.pale, padding: 14, borderRadius: 14 }}><Text style={{ color: C.green, fontWeight: '800' }}>{label[booking.status]}</Text><Text style={S.sub}>{payment.package_name} · {payment.provider === 'simulated' ? 'Không thu tiền' : formatMoney(payment.amount, payment.currency)}</Text></View>}
          {payment?.provider === 'sepay' && payment.qr_image && <View style={S.card}>
            <GuestImage uri={payment.qr_image} resizeMode="contain" accessibilityLabel="Mã QR chuyển khoản" style={{ width: '100%', height: 310, alignSelf: 'center' }} />
            <Text selectable style={S.text}>Nội dung chuyển khoản: {payment.order_code}</Text>
            <Text style={S.sub}>Quét QR bằng ứng dụng ngân hàng. Phiên tự mở khi nhận đủ tiền.</Text>
            <Pressable disabled={busy} style={{ ...S.button, ...S.secondary }} onPress={() => act(() => downloadFile('/payment/qr-download', 'photobooth-vietqr.png', true))}>
              <Text style={{ ...S.buttonText, ...S.secondaryText }}>Tải QR thanh toán</Text>
            </Pressable>
          </View>}
          {payment?.provider === 'sepay' && !payment.qr_image &&
            <Pressable disabled={busy} style={S.button} onPress={() => act(() => request(guestPath(bookingId, '/payment-intent'), token, json({ package_id: payment.package_id })))}><Text style={S.buttonText}>Thử lấy lại QR thanh toán</Text></Pressable>}
          {payment?.provider === 'payos' && payment.checkout_url?.startsWith('https://pay.payos.vn/web/') &&
            <Pressable style={S.button} onPress={() => Linking.openURL(payment.checkout_url).catch(() => setError('Không mở được trang payOS.'))}><Text style={S.buttonText}>Mở trang thanh toán payOS</Text></Pressable>}
          {payment?.provider === 'payos' && !payment.checkout_url &&
            <Pressable disabled={busy} style={S.button} onPress={() => act(() => request(guestPath(bookingId, '/payment-intent'), token, json({ package_id: payment.package_id })))}><Text style={S.buttonText}>Thử lấy lại link thanh toán</Text></Pressable>}
        </View>;
      case 'payment_rejected': return <View style={S.card}><Text style={{ ...S.text, fontWeight: '800' }}>Đơn thanh toán đã đóng</Text><Text style={S.sub}>{payment?.decision_reason || 'Bạn có thể tạo phiên mới từ kiosk.'}</Text></View>;
      case 'ready_to_capture':
      case 'capturing': {
        const capturing = booking.status === 'capturing';
        const sequence = booking.capture_sequence;
        const completed = sequence?.shots?.filter(shot => shot.status === 'completed').length || 0;
        const total = sequence?.target_count || 8;
        return <View style={Studio.section}>
          <Text style={Studio.heading}>{capturing ? 'Đang chụp tại kiosk' : 'Chọn hiệu ứng trước khi chụp'}</Text>
          <View style={Studio.panel}>
            <View>
              <StickerReviewImage live capturing={capturing}
                endpoint={guestPath(bookingId, '/camera/sticker-layers')} origin={origin} token={token}
                uri={cameraBaseUri} fallbackUri={cameraUri} style={cameraStyle} disabled={busy || capturing}
                onMove={(key, position) => setCaptureStyle(current => {
                  const style = current || selectedStyle;
                  return { ...style, sticker_positions: { ...style.sticker_positions, [key]: position } };
                })}
                onReset={() => setCaptureStyle(current => ({ ...(current || selectedStyle), sticker_positions: {} }))} />
              {capturing && <CaptureCountdown deadline={captureDeadline} shot={sequence?.current_shot || completed + 1} total={total} />}
            </View>
            <Text style={Studio.caption}>{capturing ? `${completed} / ${total} ảnh đã chụp` : 'Xem hiệu ứng trên camera trước khi bắt đầu.'}</Text>
          </View>
          {!capturing && <>
            {editor && <View style={Studio.panel}>
              <PhotoStylePicker style={selectedStyle} effects={editor.effects} overlays={editor.overlays}
                token={token} overlayUrl={overlayUrl} stickersAvailable={editor.stickersAvailable} disabled={busy} onChange={setCaptureStyle} />
            </View>}
            <Pressable disabled={busy || !editor} onPress={() => act(() => request(guestPath(bookingId, '/capture-sequence'), token, json(selectedStyle)))}
              style={[S.button, Studio.primary, (busy || !editor) && Studio.disabled]}>
              <Text style={S.buttonText}>{busy ? 'Đang chuẩn bị…' : 'Bắt đầu chụp'}</Text>
            </Pressable>
          </>}
        </View>;
      }
      case 'capture_review': return <View style={Studio.section}>
        <Text style={Studio.heading}>Xem lại bộ ảnh</Text>
        <View style={Studio.panel}>
          {reviewPhoto && reviewStyle && <StickerReviewImage key={reviewPhoto.photo_id}
            endpoint={guestPath(bookingId, '/photos/' + encodeURIComponent(reviewPhoto.photo_id) + '/sticker-layers')}
            origin={origin} token={token} style={reviewStyle} disabled={busy}
            uri={thumbnail(reviewPhoto.photo_id, { effect_id: reviewStyle.effect_id, face_overlay_ids: [] })}
            fallbackUri={thumbnail(reviewPhoto.photo_id, reviewStyle)}
            onMove={(key, position) => updateReviewStyle(style => ({ ...style,
              sticker_positions: { ...style.sticker_positions, [key]: position } }))}
            onReset={() => updateReviewStyle(style => ({ ...style, sticker_positions: {} }))} />}
          <Text style={Studio.caption}>Chọn từng ảnh để chỉnh filter và sticker.</Text>
          <ScrollView horizontal contentContainerStyle={{ gap: 8 }}>
            {photos.map(photo => {
              const selected = photo.photo_id === reviewPhoto?.photo_id;
              return <Pressable key={photo.photo_id} onPress={() => setReviewPhotoId(photo.photo_id)}
                accessibilityState={{ selected }} style={[Studio.tile, selected && Studio.tileSelected]}>
                <GuestImage uri={thumbnail(photo.photo_id, reviewChanges[photo.photo_id])} token={token}
                  style={{ width: 66, height: 58, borderRadius: 8 }} />
                <Text style={Studio.tileLabel}>Ảnh {photo.sequence_number}</Text>
              </Pressable>;
            })}
          </ScrollView>
        </View>
        {reviewPhoto && reviewStyle && editor && <View style={Studio.panel}>
          <PhotoStylePicker style={reviewStyle} effects={editor.effects} overlays={editor.overlays}
            token={token} overlayUrl={overlayUrl} stickersAvailable={editor.stickersAvailable} disabled={busy} onChange={style => updateReviewStyle(() => style)} />
        </View>}
        <View style={Studio.actions}>
          <Pressable disabled={busy || !photos.length} onPress={() => act(async () => {
            await saveReviewChanges();
            await request(guestPath(bookingId, '/capture-review/continue'), token, { method: 'POST' });
          })} style={[S.button, Studio.primary, { flex: 1 }, (busy || !photos.length) && Studio.disabled]}>
            <Text style={S.buttonText}>{busy ? 'Đang lưu…' : hasReviewChanges ? 'Lưu và chọn khung' : 'Chọn khung'}</Text>
          </Pressable>
        </View>
      </View>;
      case 'editing': return editor ? <GuestLayoutEditor key={bookingId} {...editor}
        frames={frames} photos={photos} token={token} busy={busy} thumbnail={thumbnail}
        frameUrl={id => origin + guestPath(bookingId, '/photo-frames/' + encodeURIComponent(id))}
        onPreview={async layout => (await request<{ image: string }>(
          guestPath(bookingId, '/photo-layout/preview'), token, json(layout))).image}
        onFinish={layout => act(() => request(guestPath(bookingId, '/render'), token, json(layout)))}
        onError={err => setError(err ? (err instanceof Error ? err.message : 'Không tải được bản xem trước') : '')}
      /> : <ActivityIndicator color={C.green} />;
      case 'render_failed': return <View style={S.card}>
        <Text style={S.text}>Photobook chưa tạo xong.</Text>
        <Pressable disabled={busy} onPress={() => act(() => request(guestPath(bookingId, '/render'), token, { method: 'POST' }))} style={S.button}><Text style={S.buttonText}>Thử tạo lại</Text></Pressable>
      </View>;
      case 'rendering': return <View style={S.card}><ActivityIndicator color={C.green} /><Text style={{ ...S.text, fontWeight: '800', textAlign: 'center' }}>Đang ghép photobook…</Text></View>;
      case 'completed': return <View style={S.card}>
        <Text style={{ ...S.text, fontWeight: '800', fontSize: 19 }}>Photobook đã hoàn tất</Text>
        {deliverable?.final_url && <GuestImage uri={`${origin}${deliverable.final_url}`} token={token} resizeMode="contain"
          style={{ width: '100%', height: 330, borderRadius: 12 }} />}
        <Pressable disabled={busy} onPress={() => act(() => downloadFile('/final', `photobooth-${bookingId}.jpg`))}
          style={[S.button, busy && Studio.disabled]}>
          <Text style={S.buttonText}>Tải ảnh photobooth</Text>
        </Pressable>
        <Text style={S.sub}>Hết hạn: {deliverable?.expires_at ? new Date(deliverable.expires_at * 1000).toLocaleTimeString() : 'theo cấu hình Server'}</Text>
      </View>;
      default: return <View style={S.card}><Text style={{ ...S.text, fontWeight: '800' }}>{label[booking.status] || booking.status}</Text><Text style={S.sub}>Liên hệ nhân viên tại kiosk để được hỗ trợ.</Text></View>;
    }
  };

  useEffect(() => {
    setSelectedPackage(null);
  }, [bookingId, origin]);

  useEffect(() => {
    if (!bookingId || !token || !booking || !['created', 'payment_pending'].includes(booking.status)) return;
    let active = true;
    setPackages(null);
    setPackageError('');
    loadPackages().then(items => { if (active) setPackages(items); }).catch(err => {
      if (active) setPackageError(err instanceof Error ? err.message : 'Không tải được gói chụp.');
    });
    return () => { active = false; };
  }, [bookingId, token, booking?.status, loadPackages, packageRetry]);

  return <SafeAreaView style={S.page}><ScrollView style={S.page} contentContainerStyle={S.scroll}>
    <Pressable accessibilityRole="button" onPress={() => router.replace('/')}><Text style={{ color: C.green, fontWeight: '700' }}>‹　Về trang chủ</Text></Pressable>
    <Text style={S.title}>Phiên chụp của bạn</Text>
    {booking && <View style={{ flexDirection: 'row', alignItems: 'center', gap: 9 }}><View style={{ width: 9, height: 9, borderRadius: 10, backgroundColor: C.green }} /><Text style={{ color: C.green, fontWeight: '800' }}>{booking.payment_test_passed && booking.status === 'ready_to_capture' ? 'Chụp thử · sẵn sàng chụp' : label[booking.status] || booking.status}</Text></View>}
    {content()}
    {!!error && <View style={{ ...S.card, borderColor: '#F0B7B7' }}><Text style={{ color: C.red }}>{error}</Text><Pressable onPress={() => token ? refresh() : setRetry(value => value + 1)}><Text style={{ color: C.green, fontWeight: '700' }}>Thử tải lại</Text></Pressable></View>}
    {booking && <Text style={S.sub}>Mã phiên {booking.booking_id.slice(0, 8)}　·　{booking.device_id}</Text>}
  </ScrollView></SafeAreaView>;
}
