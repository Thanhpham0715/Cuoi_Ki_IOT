import { useFocusEffect, useRouter } from 'expo-router';
import { useCallback, useState } from 'react';
import { Pressable, ScrollView, Text, View } from 'react-native';
import { readGuests, SavedGuest } from '@/src/guestStore';
import { api, Booking, guestPath } from '@/src/api';
import { C, S } from '@/src/ui';

export default function HistoryScreen() {
  const [items, setItems] = useState<(SavedGuest & { booking?: Booking; error?: string })[]>([]);
  const router = useRouter();
  useFocusEffect(useCallback(() => {
    let live = true;
    readGuests().then(async guests => {
      const values = await Promise.all(guests.map(async guest => {
        try { return { ...guest, booking: await api<Booking>(guestPath(guest.bookingId), guest.token, undefined, guest.origin) }; }
        catch (error) { return { ...guest, error: error instanceof Error ? error.message : 'Phiên không còn khả dụng' }; }
      }));
      if (live) setItems(values);
    });
    return () => { live = false; };
  }, []));
  return <ScrollView style={S.page} contentContainerStyle={S.scroll}>
    <Text style={S.title}>Lịch sử phiên</Text><Text style={S.sub}>Phiên guest được lưu trên thiết bị và có thể hết hạn.</Text>
    {!items.length && <View style={S.card}><Text style={S.text}>Chưa có phiên chụp nào.</Text></View>}
    {items.map(item => <Pressable key={item.bookingId} onPress={() => router.push({ pathname: '/guest', params: { bookingId: item.bookingId } })} style={S.card}>
      <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' }}><Text style={{ ...S.text, fontWeight: '800' }}>Phiên chụp</Text><Text style={{ color: C.green, fontWeight: '700' }}>{item.booking?.status || 'Không khả dụng'}</Text></View>
      <Text style={S.sub}>{item.error || (item.booking ? new Date(item.booking.created_at * 1000).toLocaleString() : 'Đang tải…')}</Text>
      <Text style={S.sub}>Mã: {item.bookingId.slice(0, 8)}…　›</Text>
    </Pressable>)}
  </ScrollView>;
}
