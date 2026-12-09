import { Tabs } from 'expo-router';
import { Text } from 'react-native';
import { C } from '@/src/ui';

export default function TabLayout() {
  return <Tabs screenOptions={{ headerShown: false, tabBarActiveTintColor: C.green, tabBarInactiveTintColor: '#9AA1A8', tabBarStyle: { height: 64, paddingTop: 7, paddingBottom: 8, borderTopColor: '#E8ECE9', backgroundColor: 'white' }, tabBarLabelStyle: { fontSize: 11, fontWeight: '600' } }}>
    <Tabs.Screen name="index" options={{ title: 'Trang chủ', tabBarLabel: 'Trang chủ', tabBarIcon: ({ color }) => <Text style={{ color, fontSize: 19 }}>⌂</Text> }} />
    <Tabs.Screen name="two" options={{ title: 'Lịch sử', tabBarLabel: 'Lịch sử', tabBarIcon: ({ color }) => <Text style={{ color, fontSize: 17 }}>◷</Text> }} />
    <Tabs.Screen name="settings" options={{ title: 'Cài đặt', tabBarLabel: 'Cài đặt', tabBarIcon: ({ color }) => <Text style={{ color, fontSize: 18 }}>⚙</Text> }} />
  </Tabs>;
}
