// iOS and Android: the system share sheet. The web build uses shareLink.web.js.
import { Platform, Share } from 'react-native';

export async function shareLink(url) {
  // iOS shares `url` and `message` as two separate items; Android ignores `url`.
  await Share.share(Platform.OS === 'ios' ? { url } : { message: url });
  return 'shared';
}
