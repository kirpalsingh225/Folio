import { MLCEngine, prebuiltAppConfig, deleteModelAllInfoInCache } from '@mlc-ai/web-llm';
import models from '../static/device-models.json';
import { generate } from './protocol.mjs';

let engine = null;
let modelId = null;
let cancelled = false;
let busy = false;
self.onmessage = async ({ data }) => {
  const { type, id } = data;
  if (type === 'stop') {
    cancelled = true;
    engine?.interruptGenerate();
    return;
  }
  try {
    if (type === 'load') {
      if (busy) throw Error('The local model is busy. Stop the response first.');
      const selected = models.find((model) => model.id === data.modelId);
      if (!selected) throw Error('Unsupported on-device model.');
      const record = prebuiltAppConfig.model_list.find((model) => model.model_id === selected.id);
      if (!record) throw Error('This model is not available in the installed WebLLM version.');
      await engine?.unload();
      engine = new MLCEngine({
        appConfig: { model_list: [record], cacheBackend: 'cache' },
        initProgressCallback: (progress) =>
          self.postMessage({
            type: 'progress',
            id,
            progress: progress.progress,
            text: progress.text,
          }),
      });
      await engine.reload(selected.id, { context_window_size: selected.context_tokens });
      modelId = selected.id;
      self.postMessage({ type: 'loaded', id, modelId });
    } else if (type === 'generate') {
      if (!engine || modelId !== data.modelId || busy)
        throw Error('Enable an on-device model before sending a message.');
      busy = true;
      cancelled = false;
      try {
        const selected = models.find((model) => model.id === modelId);
        await generate(
          engine,
          data.request,
          (delta) => self.postMessage({ type: 'delta', id, delta }),
          () => cancelled,
          selected.context_tokens,
          modelId,
        );
        self.postMessage({ type: 'complete', id });
      } finally {
        busy = false;
      }
    } else if (type === 'unload') {
      if (busy) throw Error('Stop the response before unloading its model.');
      await engine?.unload();
      engine = null;
      modelId = null;
      self.postMessage({ type: 'unloaded', id });
    } else if (type === 'delete_cache') {
      const selected = models.find((model) => model.id === data.modelId);
      if (!selected) throw Error('Unsupported on-device model.');
      await deleteModelAllInfoInCache(selected.id);
      self.postMessage({ type: 'cache_deleted', id });
    }
  } catch (error) {
    self.postMessage({
      type: 'error',
      id,
      message:
        error.name === 'AbortError'
          ? 'Response stopped.'
          : String(error.message || 'On-device generation failed.'),
    });
  }
};
