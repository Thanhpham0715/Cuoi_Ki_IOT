import { useLocalSearchParams, useRouter } from 'expo-router';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ActivityIndicator, Alert, Linking, Platform, Pressable, ScrollView, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import * as FileSystem from 'expo-file-system/legacy';
import * as Sharing from 'expo-sharing';
import { api, API_URL, Booking, Frame, guestPath, json, parseGuestQr, Photo } from '@/src/api';
import { readGuests, saveGuest } from '@/src/guestStore';
import { C, S } from '@/src/ui';
import { GuestImage } from '@/components/GuestImage';
import { GuestLayoutEditor, type Effect, type Layout, type Overlay } from '@/components/GuestLayoutEditor';

const label: Record<string, string> = {
  created: 'Chọn gói để bắt đầu', payment_pending: 'Đang chờ thanh toán', paid_pending_admin: 'Chờ nhân viên xác nhận demo',
  ready_to_capture: 'Đã thanh toán · sẵn sàng chụp', capturing: 'Đang chụp 8 ảnh', capture_review: 'Xem lại ảnh', editing: 'Chọn ảnh và thiết kế khung',
  rendering: 'Đang tạo photobook', completed: 'Ảnh đã sẵn sàng', payment_rejected: 'Thanh toán chưa hoàn tất',
  cancelled: 'Phiên đã hủy', expired: 'Phiên đã hết hạn', capture_failed: 'Chụp ảnh gặp lỗi', render_failed: 'Tạo photobook gặp lỗi',
};
const display = (item: any) => item?.name || item?.label || item?.id || item?.effect_id || item?.frame_id || item?.overlay_id || 'Mục';
const formatMoney = (n: number, currency = 'VND') => new Intl.NumberFormat('vi-VN', { style: 'currency', currency }).format(n);
type Redeemed = { booking_id: string; access_token: string };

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
  const [packages, setPackages] = useState<any[]>([]); const [payment, setPayment] = useState<any>(null);
  const [selectedPackage, setSelectedPackage] = useState<any>(null);
  const [photos, setPhotos] = useState<Photo[]>([]); const [frames, setFrames] = useState<Frame[]>([]);
  const [editor, setEditor] = useState<{ effects: Effect[]; overlays: Overlay[]; defaultEffect: string; defaultOverlay?: string | null; saved?: Layout }>();
  const [deliverable, setDeliverable] = useState<any>(null);
  const loadedStage = useRef('');
  const latestRefresh = useRef(0);
  const [busy, setBusy] = useState(false); const [error, setError] = useState('');

  const refresh = useCallback(async (id = bookingId, access = token, serverOrigin = origin) => {
    if (!id || !access) return;
    const requestNumber = ++latestRefresh.current;
    try {
      const current = await api<Booking>(guestPath(id), access, undefined, serverOrigin);
      if (requestNumber !== latestRefresh.current) return;
      const key = id + ':' + current.status;
      if (loadedStage.current !== key) {
        if (['created', 'payment_pending', 'paid_pending_admin', 'payment_rejected'].includes(current.status)) {
          setPayment(await api(guestPath(id, '/payment'), access, undefined, serverOrigin));
        }
        if (['capture_review', 'editing'].includes(current.status)) {
          const pictures = await api<Photo[]>(guestPath(id, '/photos'), access, undefined, serverOrigin);
          if (requestNumber !== latestRefresh.current) return;
          if (current.status === 'editing') {
            const options = await api<any>(guestPath(id, '/photo-layout/options'), access, undefined, serverOrigin);
            if (requestNumber !== latestRefresh.current) return;
            setFrames(options.frame_templates || []);
            setEditor({
              effects: options.effects || [],
              overlays: options.face_overlay_model_available ? options.face_overlays || [] : [],
              defaultEffect: options.default_effect_id || 'original',
              defaultOverlay: options.default_overlay_id,
              saved: options.photo_layout,
            });
          }
          setPhotos(pictures);
        }
        if (current.status === 'completed') {
          setDeliverable(await api(guestPath(id, '/deliverable'), access, undefined, serverOrigin));
        }
        loadedStage.current = key;
      }
      if (requestNumber !== latestRefresh.current) return;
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
          if (!/^[A-Za-z0-9_-]{32,128}$/.test(code)) throw new Error('Mã QR phiên không hợp lệ.');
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
    const timer = setInterval(() => refresh(), 2500); return () => clearInterval(timer);
  }, [bookingId, token, booking?.status, refresh]);

  const act = async (fn: () => Promise<any>) => {
    if (busy) return;
    setBusy(true); setError('');
    try { await fn(); await refresh(); }
    catch (err) { setError(err instanceof Error ? err.message : 'Thao tác thất bại'); }
    finally { setBusy(false); }
  };
  const thumbnail = (id: string, effect = 'original', overlay?: string | null) => origin + guestPath(bookingId,
    '/photos/' + encodeURIComponent(id) + '/preview?effect_id=' + encodeURIComponent(effect)
    + (overlay ? '&overlay_id=' + encodeURIComponent(overlay) : ''));

  const download = async () => {
    const path = guestPath(bookingId, '/download');
    if (Platform.OS === 'web') {
      const response = await fetch(`${origin}${path}`, { headers: { Authorization: `Bearer ${token}` } });
      if (!response.ok) throw new Error('Không tải được file. Có thể phiên đã hết hạn.');
      const url = URL.createObjectURL(await response.blob()); const anchor = document.createElement('a'); anchor.href = url; anchor.download = `photobooth-${bookingId}.zip`; anchor.click(); URL.revokeObjectURL(url); return;
    }
    const target = `${FileSystem.cacheDirectory || ''}photobooth-${bookingId}.zip`;
    const result = await FileSystem.downloadAsync(`${origin}${path}`, target, { headers: { Authorization: `Bearer ${token}` } });
    if (result.status < 200 || result.status >= 300) throw new Error('Không tải được file. Có thể phiên đã hết hạn.');
    if (await Sharing.isAvailableAsync()) await Sharing.shareAsync(result.uri, { mimeType: 'application/zip', dialogTitle: 'Lưu ảnh Photobooth' });
    else Alert.alert('Đã tải file', result.uri);
  };

  const content = () => {
    if (!booking) return <View style={S.card}><Text style={{ ...S.text, fontWeight: '800' }}>{code ? 'Đang kết nối phiên…' : 'Phiên guest'}</Text><Text style={S.sub}>{error || 'Đang tải trạng thái từ Server.'}</Text>{!code && !bookingId && <Pressable onPress={() => router.replace('/scan')} style={S.button}><Text style={S.buttonText}>Quét QR</Text></Pressable>}</View>;
    switch (booking.status) {
      case 'created': case 'payment_pending': case 'paid_pending_admin':
        return <View style={S.card}><Text style={{ ...S.text, fontWeight: '800', fontSize: 18 }}>Thanh toán phiên chụp</Text><Text style={S.sub}>Giao dịch đang được mô phỏng. Sau khi gửi yêu cầu, nhân viên xác nhận trên web Admin.</Text>
          {!payment && packages.map(item => <Pressable key={item.id} accessibilityRole="button" accessibilityState={{ selected: selectedPackage?.id === item.id }} disabled={busy || (item.provider === 'payos' && item.amount <= 0)} onPress={() => setSelectedPackage(item)} style={{ ...S.card, borderColor: selectedPackage?.id === item.id ? C.green : C.line, flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' }}><View style={{ flex: 1 }}><Text style={{ ...S.text, fontWeight: '700' }}>{item.name}</Text><Text style={S.sub}>{item.provider === 'payos' ? (item.amount > 0 ? formatMoney(item.amount, item.currency) : 'Chưa mở bán') : 'Demo · Không thu tiền'}</Text>{!!item.description && <Text style={S.sub}>{item.description}</Text>}</View><Text style={{ color: C.green, fontWeight: '800' }}>{selectedPackage?.id === item.id ? 'Đã chọn ✓' : 'Chọn　›'}</Text></Pressable>)}
          {!payment && selectedPackage && <Pressable disabled={busy} style={S.button} onPress={() => act(() => request(guestPath(bookingId, '/payment-intent'), token, json({ package_id: selectedPackage.id })))}><Text style={S.buttonText}>{busy ? 'Đang gửi…' : selectedPackage.provider === 'payos' ? 'Tạo đơn thanh toán' : 'Gửi Admin duyệt'}</Text></Pressable>}
          {payment && <View style={{ backgroundColor: C.pale, padding: 14, borderRadius: 14 }}><Text style={{ color: C.green, fontWeight: '800' }}>{label[booking.status]}</Text><Text style={S.sub}>{payment.package_name} · {formatMoney(payment.amount, payment.currency)}</Text></View>}
          {payment?.provider === 'payos' && payment.checkout_url?.startsWith('https://pay.payos.vn/web/') &&
            <Pressable style={S.button} onPress={() => Linking.openURL(payment.checkout_url).catch(() => setError('Không mở được trang payOS.'))}><Text style={S.buttonText}>Mở trang thanh toán payOS</Text></Pressable>}
          {payment?.provider === 'payos' && !payment.checkout_url &&
            <Pressable disabled={busy} style={S.button} onPress={() => act(() => request(guestPath(bookingId, '/payment-intent'), token, json({ package_id: payment.package_id })))}><Text style={S.buttonText}>Thử lấy lại link thanh toán</Text></Pressable>}
          {!packages.length && !payment && <Text style={S.sub}>Đang tải gói thanh toán…</Text>}
        </View>;
      case 'payment_rejected': return <View style={S.card}><Text style={{ ...S.text, fontWeight: '800' }}>Đơn thanh toán đã đóng</Text><Text style={S.sub}>{payment?.decision_reason || 'Bạn có thể tạo phiên mới từ kiosk.'}</Text></View>;
      case 'ready_to_capture': return <View style={S.card}><Text style={{ ...S.text, fontWeight: '800', fontSize: 19 }}>Đã xác nhận thanh toán</Text><Text style={S.sub}>Kiosk sẽ chụp liên tiếp 8 ảnh. Bạn có thể xem lại trước khi chọn ảnh làm photobook.</Text><Pressable onPress={() => act(() => request(guestPath(bookingId, '/capture-sequence'), token, { method: 'POST' }))} style={S.button}><Text style={S.buttonText}>Bắt đầu chụp ✨</Text></Pressable></View>;
      case 'capturing': return <View style={S.card}><ActivityIndicator color={C.green} /><Text style={{ ...S.text, fontWeight: '800', textAlign: 'center' }}>Đang chụp tại kiosk</Text><Text style={{ ...S.sub, textAlign: 'center' }}>Ảnh sẽ xuất hiện ở đây khi hoàn tất. Dùng các nút vật lý trên kiosk để điều khiển.</Text><Text style={{ ...S.sub, textAlign: 'center' }}>{booking.capture_sequence?.shots?.filter((shot: any) => shot.status === 'completed').length || 0} / {booking.capture_sequence?.target_count || 8} ảnh</Text></View>;
      case 'capture_review': return <View style={S.card}><Text style={{ ...S.text, fontWeight: '800', fontSize: 19 }}>Xem lại 8 ảnh</Text><Text style={S.sub}>Chọn tiếp tục để vào bước thiết kế, hoặc chụp lại nếu cần.</Text><ScrollView horizontal contentContainerStyle={{ gap: 8 }}>{photos.map(photo => <View key={photo.photo_id} style={{ borderRadius: 12, overflow: 'hidden' }}><GuestImage uri={thumbnail(photo.photo_id)} token={token} style={{ width: 92, height: 110 }} /><Text style={{ textAlign: 'center', padding: 5 }}>Ảnh {photo.sequence_number}</Text></View>)}</ScrollView><View style={{ flexDirection: 'row', gap: 10 }}><Pressable onPress={() => act(() => request(guestPath(bookingId, '/capture-sequence/retake'), token, { method: 'POST' }))} style={{ ...S.button, flex: 1, ...S.secondary }}><Text style={{ ...S.buttonText, ...S.secondaryText }}>Chụp lại</Text></Pressable><Pressable onPress={() => act(() => request(guestPath(bookingId, '/capture-review/continue'), token, { method: 'POST' }))} style={{ ...S.button, flex: 1 }}><Text style={S.buttonText}>Tiếp tục</Text></Pressable></View></View>;
      case 'editing': return editor ? <GuestLayoutEditor key={bookingId} {...editor}
        frames={frames} photos={photos} token={token} busy={busy} thumbnail={thumbnail}
        frameUrl={id => origin + guestPath(bookingId, '/photo-frames/' + encodeURIComponent(id))}
        overlayUrl={id => origin + guestPath(bookingId, '/face-overlays/' + encodeURIComponent(id))}
        onPreview={async layout => (await request<{ image: string }>(
          guestPath(bookingId, '/photo-layout/preview'), token, json(layout))).image}
        onFinish={layout => act(() => request(guestPath(bookingId, '/render'), token, json(layout)))}
        onError={err => setError(err ? (err instanceof Error ? err.message : 'Không tải được bản xem trước') : '')}
      /> : <ActivityIndicator color={C.green} />;
      case 'render_failed': return <View style={S.card}>
        <Text style={S.text}>Photobook chưa tạo xong.</Text>
        <Pressable disabled={busy} onPress={() => act(() => request(guestPath(bookingId, '/render'), token, { method: 'POST' }))} style={S.button}><Text style={S.buttonText}>Thử tạo lại</Text></Pressable>
      </View>;
      case 'rendering': return <View style={S.card}><ActivityIndicator color={C.green} /><Text style={{ ...S.text, fontWeight: '800', textAlign: 'center' }}>Đang ghép photobook và đóng gói ảnh gốc…</Text></View>;
      case 'completed': return <View style={S.card}><Text style={{ ...S.text, fontWeight: '800', fontSize: 19 }}>Photobook đã hoàn tất 🎉</Text><Text style={S.sub}>Tải ZIP gồm ảnh raw của phiên và photobook cuối. Kết quả sẽ hết hạn theo thời hạn Server.</Text>{deliverable?.final_url && <GuestImage uri={`${origin}${deliverable.final_url}`} token={token} resizeMode="contain" style={{ width: '100%', height: 330, borderRadius: 12 }} />}<Pressable onPress={() => act(download)} style={S.button}><Text style={S.buttonText}>Tải ảnh gốc + photobook ZIP</Text></Pressable><Text style={S.sub}>Hết hạn: {deliverable?.expires_at ? new Date(deliverable.expires_at * 1000).toLocaleTimeString() : 'theo cấu hình Server'}</Text></View>;
      default: return <View style={S.card}><Text style={{ ...S.text, fontWeight: '800' }}>{label[booking.status] || booking.status}</Text><Text style={S.sub}>Liên hệ nhân viên tại kiosk để được hỗ trợ.</Text></View>;
    }
  };

  useEffect(() => {
    if (!bookingId || !token || !booking || !['created', 'payment_pending'].includes(booking.status)) return;
    api<any[]>(guestPath(bookingId, '/payment-packages'), token, undefined, origin).then(setPackages).catch(err => setError(err.message));
  }, [bookingId, token, booking?.status, origin]);

  return <SafeAreaView style={S.page}><ScrollView style={S.page} contentContainerStyle={S.scroll}>
    <Pressable accessibilityRole="button" onPress={() => router.replace('/')}><Text style={{ color: C.green, fontWeight: '700' }}>‹　Về trang chủ</Text></Pressable>
    <Text style={S.title}>Phiên chụp của bạn</Text>
    {booking && <View style={{ flexDirection: 'row', alignItems: 'center', gap: 9 }}><View style={{ width: 9, height: 9, borderRadius: 10, backgroundColor: C.green }} /><Text style={{ color: C.green, fontWeight: '800' }}>{label[booking.status] || booking.status}</Text></View>}
    {content()}
    {!!error && <View style={{ ...S.card, borderColor: '#F0B7B7' }}><Text style={{ color: C.red }}>{error}</Text><Pressable onPress={() => token ? refresh() : setRetry(value => value + 1)}><Text style={{ color: C.green, fontWeight: '700' }}>Thử tải lại</Text></Pressable></View>}
    {booking && <Text style={S.sub}>Mã phiên {booking.booking_id.slice(0, 8)}　·　{booking.device_id}</Text>}
  </ScrollView></SafeAreaView>;
}
