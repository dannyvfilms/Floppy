import { Alert } from 'react-native';

// The phone's own yes/no alert. It dims the whole screen, including a sheet's system buttons,
// which a dialog drawn inside the sheet cannot reach.
export const hasSystemConfirm = true;

export function systemConfirm({ title, message, cancelLabel, confirmLabel, onCancel, onConfirm }) {
  Alert.alert(title, message, [
    { text: cancelLabel, style: 'cancel', onPress: onCancel },
    { text: confirmLabel, style: 'destructive', onPress: onConfirm },
  ], { cancelable: true, onDismiss: onCancel });
}
