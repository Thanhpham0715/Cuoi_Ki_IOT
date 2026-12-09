import { useEffect, useRef, useState } from 'react';
import { AppState, Image, Platform, StyleSheet, Text, View, type ImageProps } from 'react-native';

type Props = Omit<ImageProps, 'source'> & { uri: string; token?: string; refreshMs?: number };
type Status = 'loading' | 'error' | 'ready';

function ImageStatus({ status }: { status: Status }) {
  if (status === 'ready') return null;
  return <Text style={{ color: '#64776b', fontSize: 12, textAlign: 'center' }}>
    {status === 'error' ? 'Ảnh chưa tải được' : 'Đang tải ảnh…'}
  </Text>;
}

function WebGuestImage({ uri, token, refreshMs, style, resizeMode, accessibilityLabel }: Props) {
  const mount = useRef<HTMLDivElement>(null);
  const displayed = useRef<string | null>(null);
  const [status, setStatus] = useState<Status>('loading');
  const fit = resizeMode === 'contain' || resizeMode === 'stretch' || resizeMode === 'center'
    ? ({ contain: 'contain', stretch: 'fill', center: 'none' } as const)[resizeMode] : 'cover';

  useEffect(() => {
    const host = mount.current;
    setStatus('loading');
    return () => {
      host?.replaceChildren();
      if (displayed.current) URL.revokeObjectURL(displayed.current);
      displayed.current = null;
    };
  }, [token]);

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let etag: string | null = null;
    async function load() {
      if (refreshMs && document.hidden) return;
      const headers = new Headers({ Authorization: 'Bearer ' + token });
      if (etag) headers.set('If-None-Match', etag);
      const response = await fetch(uri, { headers, signal: controller.signal });
      if (response.status === 304) return;
      if (!response.ok) throw new Error('Image request failed');
      const nextUrl = URL.createObjectURL(await response.blob());
      const next = new window.Image();
      next.alt = accessibilityLabel || '';
      next.style.cssText = `display:block;width:100%;height:100%;object-fit:${fit}`;
      next.src = nextUrl;
      try {
        await next.decode();
        if (controller.signal.aborted || !mount.current) return;
        const previousUrl = displayed.current;
        mount.current.replaceChildren(next);
        displayed.current = nextUrl;
        etag = response.headers.get('ETag');
        if (previousUrl) URL.revokeObjectURL(previousUrl);
        setStatus('ready');
      } finally {
        if (displayed.current !== nextUrl) URL.revokeObjectURL(nextUrl);
      }
    }
    function poll() {
      void load().catch(() => {
        if (!controller.signal.aborted && !displayed.current) setStatus('error');
      }).finally(() => {
        if (!controller.signal.aborted && refreshMs) timer = setTimeout(poll, refreshMs);
      });
    }
    poll();
    return () => {
      controller.abort();
      if (timer) clearTimeout(timer);
    };
  }, [uri, token, refreshMs, fit, accessibilityLabel]);

  return <View style={[style, { overflow: 'hidden', alignItems: 'center', justifyContent: 'center' }]}>
    <ImageStatus status={status} />
    <div ref={mount} style={{ position: 'absolute', inset: 0 }} />
  </View>;
}

function DirectImage({ uri, style, onLoad, onError, ...props }: Props) {
  const [status, setStatus] = useState<Status>('loading');
  return <View style={[style, { overflow: 'hidden', alignItems: 'center', justifyContent: 'center' }]}>
    <Image {...props} source={{ uri }}
      style={[StyleSheet.absoluteFill, { width: '100%', height: '100%' }]}
      onLoad={event => { setStatus('ready'); onLoad?.(event); }}
      onError={event => { setStatus('error'); onError?.(event); }} />
    <ImageStatus status={status} />
  </View>;
}

function readDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(reader.error);
    reader.onload = () => {
      if (typeof reader.result === 'string') resolve(reader.result);
      else reject(new Error('Không đọc được dữ liệu ảnh.'));
    };
    reader.readAsDataURL(blob);
  });
}

type Frame = { id: number; uri: string };
type PendingFrame = {
  id: number; slot: 0 | 1; deadline: number; accept: () => void;
};

function NativeGuestImage({ uri, token, refreshMs, style, onLoad, onError, ...props }: Props) {
  const [frames, setFrames] = useState<[Frame?, Frame?]>([]);
  const [visibleSlot, setVisibleSlot] = useState<0 | 1>();
  const visible = useRef<0 | 1 | undefined>(undefined);
  const pending = useRef<PendingFrame | undefined>(undefined);
  const nextId = useRef(0);
  const [status, setStatus] = useState<Status>('loading');

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let etag: string | null = null;
    async function poll() {
      try {
        if (refreshMs && (AppState.currentState === 'background' || AppState.currentState === 'inactive')) return;
        if (pending.current) {
          if (Date.now() < pending.current.deadline) return;
          pending.current = undefined;
          if (visible.current === undefined) setStatus('error');
        }
        const headers = new Headers({ Authorization: 'Bearer ' + token });
        if (etag) headers.set('If-None-Match', etag);
        const response = await fetch(uri, { headers, signal: controller.signal });
        if (response.status === 304) return;
        if (!response.ok) throw new Error('Image request failed');
        const blob = await response.blob() as Blob & { close?: () => void };
        try {
          const next = await readDataUrl(blob);
          if (controller.signal.aborted) return;
          const slot = visible.current === 0 ? 1 : 0;
          const frame = { id: ++nextId.current, uri: next };
          const receivedEtag = response.headers.get('ETag');
          // Keep the displayed image mounted until native decoding finishes in the other slot.
          pending.current = { id: frame.id, slot, deadline: Date.now() + 3000,
            accept: () => { etag = receivedEtag; } };
          setFrames(previous => slot === 0 ? [frame, previous[1]] : [previous[0], frame]);
        } finally {
          blob.close?.();
        }
      } catch {
        if (!controller.signal.aborted && visible.current === undefined) setStatus('error');
      } finally {
        if (refreshMs && !controller.signal.aborted) timer = setTimeout(poll, refreshMs);
      }
    }
    void poll();
    return () => {
      controller.abort();
      if (timer) clearTimeout(timer);
      pending.current = undefined;
    };
  }, [uri, token, refreshMs]);

  return <View style={[style, { overflow: 'hidden', alignItems: 'center', justifyContent: 'center' }]}>
    {frames.map((frame, slot) => frame && <Image key={frame.id} {...props}
      source={{ uri: frame.uri }} fadeDuration={0} accessible={slot === visibleSlot}
      style={[StyleSheet.absoluteFill, { width: '100%', height: '100%', opacity: slot === visibleSlot ? 1 : 0 }]}
      onLoad={event => {
        const next = pending.current;
        if (next?.id !== frame.id) return;
        pending.current = undefined;
        next.accept();
        visible.current = next.slot;
        setVisibleSlot(next.slot);
        setStatus('ready');
        onLoad?.(event);
      }}
      onError={event => {
        if (pending.current?.id !== frame.id) return;
        pending.current = undefined;
        if (visible.current === undefined) setStatus('error');
        onError?.(event);
      }} />)}
    <ImageStatus status={status} />
  </View>;
}

export function GuestImage(props: Props) {
  const { uri, token, refreshMs } = props;
  const key = (token || '') + ':' + uri;
  if (!token) return <DirectImage key={key} {...props} />;
  if (Platform.OS === 'web') return <WebGuestImage key={refreshMs ? token : key} {...props} />;
  return <NativeGuestImage key={refreshMs ? token : key} {...props} />;
}
