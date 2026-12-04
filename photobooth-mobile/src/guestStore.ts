import { Platform } from 'react-native';
import * as SecureStore from 'expo-secure-store';

const KEY = 'photobooth.guest.sessions';
export type SavedGuest = { bookingId: string; token: string; savedAt: number; origin?: string };

export async function readGuests(): Promise<SavedGuest[]> {
  try {
    const raw = Platform.OS === 'web' ? localStorage.getItem(KEY) : await SecureStore.getItemAsync(KEY);
    return raw ? JSON.parse(raw) : [];
  } catch { return []; }
}
export async function saveGuest(guest: SavedGuest) {
  const guests = (await readGuests()).filter(item => item.bookingId !== guest.bookingId);
  guests.unshift(guest);
  const value = JSON.stringify(guests.slice(0, 10));
  if (Platform.OS === 'web') localStorage.setItem(KEY, value);
  else await SecureStore.setItemAsync(KEY, value);
}
export async function removeGuest(bookingId: string) {
  const value = JSON.stringify((await readGuests()).filter(item => item.bookingId !== bookingId));
  if (Platform.OS === 'web') localStorage.setItem(KEY, value);
  else await SecureStore.setItemAsync(KEY, value);
}
