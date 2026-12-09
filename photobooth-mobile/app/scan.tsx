import { CameraView, useCameraPermissions } from 'expo-camera';
import { useState } from 'react';
import { Pressable, Text, View } from 'react-native';
import { useRouter } from 'expo-router';
import { C } from '@/src/ui';

export default function ScanScreen() {
  const [permission, requestPermission] = useCameraPermissions(); const [locked, setLocked] = useState(false); const router = useRouter();
  if (!permission?.granted) return <View style={{ flex: 1, backgroundColor: C.bg, alignItems: 'center', justifyContent: 'center', padding: 28, gap: 16 }}><Text style={{ fontSize: 22, fontWeight: '800' }}>Cho phép dùng camera</Text><Text style={{ color: '#777', textAlign: 'center' }}>Camera chỉ dùng để quét QR phiên chụp.</Text><Pressable onPress={requestPermission} style={{ backgroundColor: C.green, borderRadius: 14, padding: 16 }}><Text style={{ color: 'white', fontWeight: '700' }}>Cấp quyền camera</Text></Pressable></View>;
  return <View style={{ flex: 1, backgroundColor: '#101414' }}>
    <CameraView style={{ flex: 1 }} facing="back" barcodeScannerSettings={{ barcodeTypes: ['qr'] }} onBarcodeScanned={locked ? undefined : ({ data }) => { setLocked(true); router.replace({ pathname: '/guest', params: { code: data } }); }} />
    <View pointerEvents="none" style={{ position: 'absolute', top: '37%', left: '12%', right: '12%', height: 220, borderWidth: 3, borderColor: '#42D981', borderRadius: 24 }} />
    <Text style={{ position: 'absolute', top: 70, alignSelf: 'center', color: 'white', fontSize: 18, fontWeight: '700' }}>Quét mã QR trên kiosk</Text>
  </View>;
}
