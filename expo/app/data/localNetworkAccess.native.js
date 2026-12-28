import { PermissionsAndroid, Platform } from 'react-native';

// Android 17 (API 37) blocks connections to the local network until the app holds
// ACCESS_LOCAL_NETWORK, and the system never asks on its own. A Floppy server at home
// (http://192.168.x.x) would then hang on every request, so ask once before the session
// is restored. A refusal is not an error: servers on the internet keep working.
const ACCESS_LOCAL_NETWORK = 'android.permission.ACCESS_LOCAL_NETWORK';

export async function ensureLocalNetworkAccess() {
  if (Platform.OS !== 'android' || Number(Platform.Version) < 37) return true;
  try {
    if (await PermissionsAndroid.check(ACCESS_LOCAL_NETWORK)) return true;
    return await PermissionsAndroid.request(ACCESS_LOCAL_NETWORK) === PermissionsAndroid.RESULTS.GRANTED;
  } catch {
    return false;
  }
}
