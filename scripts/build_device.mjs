import { build } from 'esbuild';
await build({
  entryPoints: ['folio/browser/worker.mjs'],
  outfile: 'folio/static/vendor/device-worker.mjs',
  bundle: true,
  format: 'esm',
  platform: 'browser',
  target: ['chrome120'],
  minify: true,
  legalComments: 'eof',
});
