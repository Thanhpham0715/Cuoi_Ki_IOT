import { useRouter } from 'expo-router';
import { useState } from 'react';
import { Pressable, ScrollView, Text, TextInput, View } from 'react-native';
import { C, S } from '@/src/ui';

export default function HomeScreen() {
  const router = useRouter(); const [code, setCode] = useState('');
  return <ScrollView style={S.page} contentContainerStyle={S.scroll}>
    <Text style={S.sub}>PHOTOBOOTH STUDIO</Text>
    <View style={{ ...S.card, backgroundColor: '#092B3A', borderColor: '#092B3A', paddingVertical: 26 }}>
      <Text style={{ color: '#A6E3C1', fontSize: 12, letterSpacing: 2 }}>CHÀO BẠN 👋</Text>
      <Text style={{ color: 'white', fontSize: 27, fontWeight: '800' }}>Lưu lại khoảnh khắc</Text>
      <Text style={{ color: '#D4E6E2', lineHeight: 22 }}>Quét mã tại kiosk để bắt đầu phiên chụp. Không cần tạo tài khoản.</Text>
      <Pressable style={S.button} onPress={() => router.push('/scan')}><Text style={S.buttonText}>Quét QR phiên chụp 　⌁</Text></Pressable>
    </View>
    <View style={S.card}>
      <Text style={{ ...S.text, fontWeight: '800', fontSize: 17 }}>Nhập mã phiên</Text>
      <Text style={S.sub}>Dùng mã từ liên kết QR nếu camera không mở được.</Text>
      <TextInput value={code} onChangeText={setCode} autoCapitalize="none" placeholder="Dán liên kết hoặc mã QR" style={S.input} />
      <Pressable style={S.button} onPress={() => router.push({ pathname: '/guest', params: { code } })}><Text style={S.buttonText}>Mở phiên</Text></Pressable>
    </View>
    <Text style={{ ...S.text, fontWeight: '800', fontSize: 19, marginTop: 4 }}>Cách sử dụng</Text>
    {['Quét QR trên màn hình kiosk', 'Thanh toán giả lập, chờ nhân viên xác nhận', 'Chụp 8 ảnh rồi chọn ảnh, khung và hiệu ứng', 'Tải ảnh gốc cùng photobook trong thời hạn lưu'].map((item, i) => <View key={item} style={{ ...S.card, flexDirection: 'row', alignItems: 'center' }}><Text style={{ color: C.green, fontSize: 20, fontWeight: '800', width: 34 }}>{i + 1}</Text><Text style={{ ...S.text, flex: 1 }}>{item}</Text></View>)}
  </ScrollView>;
}
