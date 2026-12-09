import { ScrollView, Text, View } from 'react-native';
import { API_URL } from '@/src/api';
import { C, S } from '@/src/ui';

export default function SettingsScreen() {
  return <ScrollView style={S.page} contentContainerStyle={S.scroll}>
    <Text style={S.title}>Cài đặt</Text><Text style={S.sub}>Thông tin kết nối ứng dụng.</Text>
    <View style={S.card}><Text style={{ ...S.text, fontWeight: '800' }}>Tài khoản khách</Text><Text style={S.sub}>Không cần đăng nhập. Mã truy cập được lưu trong kho bảo mật trên iOS/Android và bộ nhớ trình duyệt khi dùng web.</Text></View>
    <View style={S.card}><Text style={{ ...S.text, fontWeight: '800' }}>Server</Text><Text style={S.sub}>{API_URL}</Text><Text style={S.sub}>Cấu hình bằng biến EXPO_PUBLIC_API_URL khi chạy ứng dụng.</Text></View>
    <View style={S.card}><Text style={{ ...S.text, fontWeight: '800' }}>Thời hạn ảnh</Text><Text style={S.sub}>Mặc định 1 phút sau khi hoàn tất. Thời hạn có thể thay đổi trong cấu hình Server.</Text></View>
    <View style={{ ...S.card, backgroundColor: C.pale, borderColor: C.pale }}><Text style={{ ...S.text, color: C.green, fontWeight: '700' }}>Photobooth · Guest</Text><Text style={S.sub}>Chụp 8 ảnh · Frame chọn số ô tương ứng · Tải raw và photobook</Text></View>
  </ScrollView>;
}
