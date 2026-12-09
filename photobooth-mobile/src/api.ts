import { Platform } from 'react-native';

function httpOrigin(value?: string): string | undefined {
  if (!value) return undefined;
  try {
    const url = new URL(value);
    if (['http:', 'https:'].includes(url.protocol) && url.hostname && !url.username && !url.password) {
      return url.origin;
    }
  } catch {}
  return undefined;
}

const configuredOrigin = httpOrigin(process.env.EXPO_PUBLIC_API_URL);
const webOrigin = Platform.OS === 'web' && typeof window !== 'undefined' ? window.location.origin : undefined;
export const API_URL = configuredOrigin || webOrigin || 'http://127.0.0.1:8000';

export function parseGuestQr(value: string, apiHint?: string) {
  let code = value.trim();
  let scannedOrigin: string | undefined;
  let hintedOrigin = httpOrigin(apiHint);
  if (httpOrigin(code)) {
    const url = new URL(code);
    code = url.searchParams.get('code') || '';
    scannedOrigin = url.origin;
    hintedOrigin = httpOrigin(url.searchParams.get('api') || undefined);
  }
  if (webOrigin) {
    // A hosted web page only uses its own API or the origin set at build time.
    return { code, origin: configuredOrigin || webOrigin };
  }
  return { code, origin: hintedOrigin || configuredOrigin || scannedOrigin || API_URL };
}

export type Booking = {
  booking_id: string; session_id?: string | null; device_id: string; status: string;
  created_at: number; updated_at: number; result_expires_at?: number | null;
  payment_test_passed?: boolean; server_time?: number | null;
  capture_sequence?: {
    status: string; target_count: number; next_shot_at?: number | null;
    current_shot: number; shots: { status: string }[]; style?: PhotoStyle | null;
  } | null;
  capture_review?: any;
};
export type StickerPosition = { x: number; y: number };
export type StickerAdjustment = StickerPosition | { dx: number; dy: number; fallback: StickerPosition };
export type PhotoStyle = { effect_id: string; face_overlay_ids: string[]; sticker_positions?: Record<string, StickerAdjustment> };
export type Photo = { photo_id: string; sequence_number: number; raw_url: string; style?: PhotoStyle | null };

export function photoStyleQuery(style: PhotoStyle): string {
  const params = new URLSearchParams({ effect_id: style.effect_id });
  style.face_overlay_ids.forEach(id => params.append('overlay_ids', id));
  if (style.sticker_positions && Object.keys(style.sticker_positions).length) {
    params.set('positions', JSON.stringify(style.sticker_positions));
  }
  return params.toString();
}
export type Frame = { frame_id: string | number; name?: string; slots: any[]; [key: string]: any };

export class ApiError extends Error {
  constructor(public readonly status: number, message: string) {
    super(message);
  }
}

export async function api<T>(path: string, token?: string, init: RequestInit = {}, origin = API_URL): Promise<T> {
  const response = await fetch(`${origin}${path}`, {
    ...init,
    headers: {
      ...(init.body ? { 'Content-Type': 'application/json' } : {}),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...init.headers,
    },
  }).catch(() => {
    throw new Error(`Không kết nối được Server tại ${origin}. Kiểm tra Wi-Fi và thử lại.`);
  });
  if (!response.ok) {
    let message = `Yêu cầu thất bại (${response.status})`;
    try { const body = await response.json(); message = body.detail || message; } catch {}
    throw new ApiError(response.status, message);
  }
  if (response.status === 204) return undefined as T;
  const type = response.headers.get('content-type') || '';
  if (type.includes('application/json')) return response.json();
  return response.blob() as Promise<T>;
}

export const guestPath = (id: string, suffix = '') => `/api/v1/guest/bookings/${id}${suffix}`;
export const json = (value: unknown): RequestInit => ({ method: 'POST', body: JSON.stringify(value) });
