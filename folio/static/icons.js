'use strict';
// A small, consistent set of local line icons. No fonts, trackers, or remote assets.
window.FolioIcons = {
  paths: {
    overview: ['M3 3v18h18', 'M7 14v3m5-8v8m5-12v12'],
    folio: ['M10 19V8a4 4 0 0 1 4-4h2', 'M7 11h9'],
    alerts: ['M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9', 'M10 21h4'],
    activity: ['M3 12h4l3-8 4 16 3-8h4'],
    connections: ['M8 3v4m8-4v4M6 7h12v4a6 6 0 0 1-12 0V7Zm6 10v4'],
    plus: ['M12 5v14M5 12h14'],
    upload: ['M12 16V3m-4 4 4-4 4 4', 'M4 15v5h16v-5'],
    search: ['M10.5 18a7.5 7.5 0 1 0 0-15 7.5 7.5 0 0 0 0 15Z', 'm16 16 5 5'],
    logout: ['M9 4H4v16h5', 'M9 12h12m-4-4 4 4-4 4'],
    close: ['m6 6 12 12M6 18 18 6'],
    copy: ['M9 9h11v11H9z', 'M15 5V3H3v12h2'],
    'thumb-up': [
      'M7 10v12H3V10z',
      'm7 10 4-8a3 3 0 0 1 3 3l-1 5h6a2 2 0 0 1 2 2l-1 8a2 2 0 0 1-2 2H7',
    ],
    'thumb-down': [
      'M7 14V2H3v12z',
      'm7 14 4 8a3 3 0 0 0 3-3l-1-5h6a2 2 0 0 0 2-2l-1-8a2 2 0 0 0-2-2H7',
    ],
    file: ['M14 2H5v20h14V7l-5-5Z', 'M14 2v5h5M8 12h8m-8 4h8'],
    clock: ['M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20Z', 'M12 6v6l4 2'],
    shield: ['m12 2 9 4v6c0 5-9 10-9 10S3 17 3 12V6l9-4Z', 'm8 12 3 3 5-6'],
    check: ['m5 12 4 4L19 6'],
    message: ['M21 11a9 9 0 0 1-9 9H3l2-5a9 9 0 1 1 16-4Z'],
    book: ['M3 4h6l3 3 3-3h6v16h-6l-3 2-3-2H3V4Z', 'M12 7v15'],
  },
  create(name, size = 20) {
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg');
    for (const [key, value] of Object.entries({
      viewBox: '0 0 24 24',
      width: size,
      height: size,
      fill: 'none',
      stroke: 'currentColor',
      'stroke-width': 1.65,
      'stroke-linecap': 'round',
      'stroke-linejoin': 'round',
      'aria-hidden': 'true',
      focusable: 'false',
    }))
      svg.setAttribute(key, value);
    if (name === 'folio') {
      const tile = document.createElementNS(ns, 'rect');
      for (const [key, value] of Object.entries({
        x: 0,
        y: 0,
        width: 24,
        height: 24,
        rx: 7,
        fill: 'currentColor',
        stroke: 'none',
      }))
        tile.setAttribute(key, value);
      svg.append(tile);
    }
    for (const d of this.paths[name] || this.paths.message) {
      const path = document.createElementNS(ns, 'path');
      path.setAttribute('d', d);
      if (name === 'folio') path.setAttribute('stroke', '#fff');
      svg.append(path);
    }
    if (name === 'folio') {
      const dot = document.createElementNS(ns, 'circle');
      for (const [key, value] of Object.entries({
        cx: 19,
        cy: 5,
        r: 1.5,
        fill: '#d7f36b',
        stroke: 'none',
      }))
        dot.setAttribute(key, value);
      svg.append(dot);
    }
    return svg;
  },
};
