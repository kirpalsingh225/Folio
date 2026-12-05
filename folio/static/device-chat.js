'use strict';
// No model or worker is downloaded until the user explicitly enables this mode.
window.FolioDevice = (() => {
  let worker = null;
  let modelId = null;
  let sequence = 0;
  let idleTimer = null;
  let lifecycle = 0;
  const pending = new Map();
  function rejectPending(message) {
    for (const request of pending.values()) request.reject(Error(message));
    pending.clear();
  }
  function terminate(message = '') {
    lifecycle++;
    clearTimeout(idleTimer);
    worker?.terminate();
    worker = null;
    modelId = null;
    rejectPending('The on-device model was unloaded.');
    if (message)
      window.dispatchEvent(new CustomEvent('folio-device-state', { detail: { message } }));
  }
  function scheduleIdleUnload() {
    clearTimeout(idleTimer);
    if (modelId)
      idleTimer = setTimeout(
        () =>
          terminate('The idle model was unloaded to free your GPU. Enable it again when needed.'),
        60000,
      );
  }
  function getWorker() {
    if (worker) return worker;
    worker = new Worker('/static/vendor/device-worker.mjs', {
      type: 'module',
      name: 'folio-on-device',
    });
    worker.onmessage = ({ data }) => {
      const request = pending.get(data.id);
      if (!request) return;
      if (data.type === 'progress') return request.progress?.(data);
      if (data.type === 'delta') return request.delta?.(data.delta);
      pending.delete(data.id);
      if (data.type === 'error') request.reject(Error(data.message));
      else request.resolve(data);
    };
    worker.onerror = () => {
      terminate(
        'The browser could not run the model. Check GPU support or choose another model. Standard mode remains available.',
      );
    };
    return worker;
  }
  function rpc(type, payload = {}, handlers = {}) {
    const target = getWorker();
    const id = ++sequence;
    return new Promise((resolve, reject) => {
      pending.set(id, { resolve, reject, ...handlers });
      target.postMessage({ type, id, ...payload });
    });
  }
  async function load(selected, progress) {
    const attempt = lifecycle;
    if (!window.isSecureContext || !navigator.gpu)
      throw Error(
        'On-device AI needs a browser with WebGPU support, using HTTPS or localhost. Try a supported desktop Chrome or Edge browser.',
      );
    const adapter = await navigator.gpu.requestAdapter({ powerPreference: 'high-performance' });
    if (attempt !== lifecycle) throw new DOMException('Loading cancelled', 'AbortError');
    if (!adapter)
      throw Error(
        'Your browser could not access a compatible GPU. Use Standard mode on this device.',
      );
    if (!adapter.features.has('shader-f16'))
      throw Error(
        'This GPU does not support the precision required by these models. Use Standard mode on this device.',
      );
    try {
      const result = await rpc('load', { modelId: selected }, { progress });
      if (attempt !== lifecycle) throw new DOMException('Loading cancelled', 'AbortError');
      modelId = result.modelId;
      scheduleIdleUnload();
    } catch (error) {
      if (attempt === lifecycle) terminate();
      throw error;
    }
  }
  async function unload() {
    if (!worker) return;
    let timer;
    try {
      await Promise.race([
        rpc('unload'),
        new Promise((_, reject) => {
          timer = setTimeout(() => reject(Error('Unload timed out.')), 5000);
        }),
      ]);
    } finally {
      clearTimeout(timer);
      terminate();
    }
  }
  async function clearCache(selected) {
    await unload();
    try {
      await rpc('delete_cache', { modelId: selected });
    } finally {
      terminate();
    }
  }
  async function chat(body, onEvent, signal) {
    if (signal.aborted) throw new DOMException('Stopped', 'AbortError');
    if (!modelId) throw Error('Enable an on-device model before sending a message.');
    clearTimeout(idleTimer);
    const selected = modelId;
    const url = new URL('/api/chat/device', location.href);
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
    const socket = new WebSocket(url);
    let finished = false;
    let failure = null;
    let generating = false;
    const openingLimit = setTimeout(() => {
      failure = Error('The on-device connection timed out. No cloud fallback was used.');
      abort();
    }, 10000);
    const abort = () => {
      terminate(
        signal.aborted
          ? 'Response stopped. The model was unloaded to free your GPU.'
          : 'The model was unloaded after a connection error. No cloud fallback was used.',
      );
      socket.close();
    };
    signal.addEventListener('abort', abort, { once: true });
    try {
      await new Promise((resolve, reject) => {
        socket.onopen = () => {
          clearTimeout(openingLimit);
          if (signal.aborted) {
            abort();
            return;
          }
          socket.send(JSON.stringify({ ...body, model_id: selected }));
        };
        socket.onmessage = async ({ data }) => {
          if (finished || signal.aborted) return;
          let packet;
          try {
            packet = JSON.parse(data);
          } catch {
            failure = Error('Invalid on-device chat transport.');
            abort();
            return;
          }
          if (packet.type === 'event') {
            onEvent(packet.event);
            if (packet.event.type === 'done') {
              finished = true;
              if (packet.event.status === 'failed')
                terminate('The local reply failed. The model was unloaded to free your GPU.');
              resolve();
              socket.close();
            }
          } else if (packet.type === 'inference_request') {
            if (generating) {
              failure = Error('Overlapping local generation requests were rejected.');
              abort();
              return;
            }
            generating = true;
            onEvent({
              type: 'context_status',
              message: packet.tools.length
                ? 'Thinking on your device…'
                : 'Summarizing on your device…',
            });
            const send = (type, extra = {}) => {
              if (!signal.aborted && socket.readyState === WebSocket.OPEN)
                socket.send(JSON.stringify({ type, request_id: packet.request_id, ...extra }));
            };
            try {
              const generationLimit = setTimeout(
                () =>
                  terminate(
                    'Local generation exceeded 45 seconds. The GPU was released; use Standard mode for this question.',
                  ),
                45000,
              );
              try {
                await rpc(
                  'generate',
                  { modelId: selected, request: packet },
                  { delta: (delta) => send('inference_delta', { delta }) },
                );
              } finally {
                clearTimeout(generationLimit);
              }
              send('inference_done');
            } catch (error) {
              send('inference_error', { message: error.message });
            } finally {
              generating = false;
            }
          }
        };
        socket.onerror = () => {
          failure = Error('The on-device connection failed. Standard mode was not used.');
        };
        socket.onclose = ({ code }) => {
          if (!finished && worker)
            terminate(
              'The model was unloaded after the connection ended. Enable it again when needed.',
            );
          if (signal.aborted) reject(new DOMException('Stopped', 'AbortError'));
          else if (!finished)
            reject(
              failure ||
                Error(
                  code === 4401
                    ? 'Sign in again to use on-device chat.'
                    : code === 4409
                      ? 'Another on-device reply is already running. Wait for it to finish.'
                      : 'The on-device connection ended before completion. No cloud fallback was used.',
                ),
            );
        };
      });
    } finally {
      clearTimeout(openingLimit);
      signal.removeEventListener('abort', abort);
      scheduleIdleUnload();
    }
  }
  return { load, unload, clearCache, chat, terminate, readyModel: () => modelId };
})();
