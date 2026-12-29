import { useState } from 'react';

// One status line per card: busy flag, last error and last success message.
export function useCardStatus() {
  const [status, setStatus] = useState({ busy: false, error: '', success: '' });
  async function run(action, successMessage, failureMessage) {
    setStatus({ busy: true, error: '', success: '' });
    try {
      const result = await action();
      setStatus({ busy: false, error: '', success: typeof successMessage === 'function' ? successMessage(result) : successMessage });
      return result;
    } catch (cause) {
      const error = cause?.message || failureMessage;
      setStatus({ busy: false, error, success: '' });
      throw cause;
    }
  }
  return [status, run, setStatus];
}

