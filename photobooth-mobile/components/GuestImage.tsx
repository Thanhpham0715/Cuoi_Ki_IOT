import { useEffect, useState } from 'react';
import { Image, Text, View, type ImageProps, Platform } from 'react-native';

type Props = Omit<ImageProps, 'source'> & { uri: string; token: string };

export function GuestImage({ uri, token, ...props }: Props) {
  const [webImage, setWebImage] = useState<{ uri: string; objectUrl: string }>();
  const [failedUri, setFailedUri] = useState<string>();
  useEffect(() => {
    if (Platform.OS !== 'web') return;
    const controller = new AbortController();
    let objectUrl: string | undefined;
    async function load() {
      const response = await fetch(uri, {
        headers: { Authorization: 'Bearer ' + token },
        signal: controller.signal,
      });
      if (!response.ok) throw new Error('Image request failed');
      const blob = await response.blob();
      if (controller.signal.aborted) return;
      objectUrl = URL.createObjectURL(blob);
      setWebImage({ uri, objectUrl });
    }
    void load().catch(() => { if (!controller.signal.aborted) setFailedUri(uri); });
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [uri, token]);

  if (failedUri === uri) {
    return <View style={[props.style, { alignItems: 'center', justifyContent: 'center', backgroundColor: '#edf2ee' }]}>
      <Text style={{ color: '#67786c', fontSize: 12, textAlign: 'center' }}>Không tải được ảnh</Text>
    </View>;
  }
  const source = Platform.OS === 'web'
    ? (webImage?.uri === uri ? { uri: webImage.objectUrl } : undefined)
    : { uri, headers: { Authorization: 'Bearer ' + token } };
  return <Image {...props} source={source} onError={() => setFailedUri(uri)} />;
}
