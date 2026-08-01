/** Read headers and the complete body under one deadline and cancellation signal. */
export async function request(url, { timeoutMs, signal, read = 'json', ...options }) {
  const stop = new AbortController();
  let rejectAbort;
  const aborted = new Promise((_, reject) => { rejectAbort = reject; });
  const cancel = reason => {
    rejectAbort(reason);
    stop.abort(reason);
  };
  const onAbort = () => cancel(signal.reason ?? new DOMException('Request cancelled', 'AbortError'));
  const timer = setTimeout(() => cancel(new Error('Request timed out. Try again.')), timeoutMs);
  signal?.addEventListener('abort', onAbort, { once: true });
  if (signal?.aborted) onAbort();
  try {
    const work = async () => {
      if (stop.signal.aborted) throw stop.signal.reason;
      const response = await fetch(url, { ...options, signal: stop.signal });
      if (!response.ok) {
        // The status rides along: a caller may read a 404 as an answer.
        throw Object.assign(new Error(`Service: HTTP ${response.status}`), { status: response.status });
      }
      return await response[read]();
    };
    // Also settle with transports/body readers that fail to honor AbortSignal.
    return await Promise.race([work(), aborted]);
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener('abort', onAbort);
  }
}
