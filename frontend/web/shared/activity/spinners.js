// Pure vanilla SVG spinners adapted from n3r4zzurr0/svg-spinners
// (commit abfa05c49acf005b8b1e0ef8eb25a67a7057eb20, MIT)
// and minimal geometric fallback glyphs (ISC / Lucide-compatible stroke style).
// Zero embedded <style> tags; all motion is governed by activity.css and
// respects prefers-reduced-motion: reduce.

const SVG_NS = 'http://www.w3.org/2000/svg';

export const SPINNER_VARIANTS = Object.freeze(['ring', 'dual-ring', 'dots', 'resize']);

export const SPINNER_MARKUP = Object.freeze({
  // Adapted from svg-css/90-ring-with-bg.svg
  ring: `<svg class="act-spinner act-spinner-ring" viewBox="0 0 24 24" width="16" height="16" fill="currentColor" aria-hidden="true" focusable="false"><path d="M12,1A11,11,0,1,0,23,12,11,11,0,0,0,12,1Zm0,19a8,8,0,1,1,8-8A8,8,0,0,1,12,20Z" opacity=".22"/><path class="act-spinner-rotor" d="M10.14,1.16a11,11,0,0,0-9,8.92A1.59,1.59,0,0,0,2.46,12,1.52,1.52,0,0,0,4.11,10.7a8,8,0,0,1,6.66-6.61A1.42,1.42,0,0,0,12,2.69h0A1.57,1.57,0,0,0,10.14,1.16Z"/></svg>`,
  // Adapted from svg-css/180-ring-with-bg.svg
  'dual-ring': `<svg class="act-spinner act-spinner-dual" viewBox="0 0 24 24" width="16" height="16" fill="currentColor" aria-hidden="true" focusable="false"><path d="M12,1A11,11,0,1,0,23,12,11,11,0,0,0,12,1Zm0,19a8,8,0,1,1,8-8A8,8,0,0,1,12,20Z" opacity=".22"/><path class="act-spinner-rotor" d="M12,4a8,8,0,0,1,7.89,6.7A1.53,1.53,0,0,0,21.38,12h0a1.5,1.5,0,0,0,1.48-1.75,11,11,0,0,0-21.72,0A1.5,1.5,0,0,0,2.62,12h0a1.53,1.53,0,0,0,1.49-1.3A8,8,0,0,1,12,4Z"/></svg>`,
  // Adapted from svg-css/3-dots-fade.svg
  dots: `<svg class="act-spinner act-spinner-dots" viewBox="0 0 24 24" width="16" height="16" fill="currentColor" aria-hidden="true" focusable="false"><circle class="act-spinner-dot act-spinner-dot-1" cx="4" cy="12" r="2.6"/><circle class="act-spinner-dot act-spinner-dot-2" cx="12" cy="12" r="2.6"/><circle class="act-spinner-dot act-spinner-dot-3" cx="20" cy="12" r="2.6"/></svg>`,
  // Adapted from svg-css/ring-resize.svg
  resize: `<svg class="act-spinner act-spinner-resize" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" aria-hidden="true" focusable="false"><g class="act-spinner-rotor"><circle class="act-spinner-stroke" cx="12" cy="12" r="9" stroke-width="2.5"/></g></svg>`,
});

export function getSpinnerMarkup(variant = 'ring') {
  return SPINNER_MARKUP[variant] || SPINNER_MARKUP.ring;
}

export function spinnerVariantForType(type) {
  switch (type) {
    case 'reasoning':
      return 'dots';
    case 'external_agent':
      return 'dual-ring';
    case 'search':
    case 'source_read':
      return 'resize';
    default:
      return 'ring';
  }
}

export const STATUS_ICON_MARKUP = Object.freeze({
  completed: `<svg class="act-glyph act-glyph-ok" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><circle cx="12" cy="12" r="9"/><path d="m8.5 12.2 2.3 2.3 4.7-4.8"/></svg>`,
  failed: `<svg class="act-glyph act-glyph-bad" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><circle cx="12" cy="12" r="9"/><path d="m15 9-6 6M9 9l6 6"/></svg>`,
  waiting_user: `<svg class="act-glyph act-glyph-wait" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><circle cx="12" cy="12" r="9"/><path d="M12 7.5V12l3 2"/></svg>`,
  cancelled: `<svg class="act-glyph act-glyph-cancel" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><circle cx="12" cy="12" r="9"/><path d="M5.7 5.7 18.3 18.3"/></svg>`,
  unknown: `<svg class="act-glyph act-glyph-unknown" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><circle cx="12" cy="12" r="9" stroke-dasharray="3 3"/><path d="M9.7 9.5a2.4 2.4 0 0 1 4.6.8c0 1.6-2.3 2-2.3 3.2"/><circle cx="12" cy="17" r=".8" fill="currentColor" stroke="none"/></svg>`,
});

export const TYPE_ICON_MARKUP = Object.freeze({
  reasoning: `<svg class="act-glyph" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M9.5 4a3.5 3.5 0 0 0-3.3 4.6A3.2 3.2 0 0 0 5 14.2 3.5 3.5 0 0 0 9.5 20H11V4Z"/><path d="M14.5 4a3.5 3.5 0 0 1 3.3 4.6 3.2 3.2 0 0 1 1.2 5.6A3.5 3.5 0 0 1 14.5 20H13V4Z"/></svg>`,
  chain_of_thought: `<svg class="act-glyph" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><circle cx="6" cy="6" r="2.2"/><circle cx="6" cy="18" r="2.2"/><circle cx="18" cy="12" r="2.2"/><path d="M8.2 6h4.3a3 3 0 0 1 3 3v.8M8.2 18h4.3a3 3 0 0 0 3-3v-.8"/></svg>`,
  search: `<svg class="act-glyph" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.8-3.8"/></svg>`,
  source_read: `<svg class="act-glyph" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v16H6.5A2.5 2.5 0 0 0 4 21.5Z"/><path d="M4 5.5V20"/></svg>`,
  tool: `<svg class="act-glyph" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M14.7 6.3a4.5 4.5 0 0 0-5.8 5.8L4 17a2.1 2.1 0 1 0 3 3l4.9-4.9a4.5 4.5 0 0 0 5.8-5.8l-2.6 2.6-2.4-2.4Z"/></svg>`,
  mcp: `<svg class="act-glyph" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M8 7V3M16 7V3M5 7h14v4a7 7 0 0 1-14 0V7Z"/><path d="M12 18v3"/></svg>`,
  skill: `<svg class="act-glyph" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="m12 3 2.4 5.6L20 11l-5.6 2.4L12 19l-2.4-5.6L4 11l5.6-2.4Z"/></svg>`,
  external_agent: `<svg class="act-glyph" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><rect x="4" y="7" width="16" height="12" rx="3.5"/><path d="M12 3v4M9 12.5h.01M15 12.5h.01M9.5 16h5"/></svg>`,
  memory: `<svg class="act-glyph" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><ellipse cx="12" cy="6" rx="7" ry="3"/><path d="M5 6v6c0 1.7 3.1 3 7 3s7-1.3 7-3V6"/><path d="M5 12v6c0 1.7 3.1 3 7 3s7-1.3 7-3v-6"/></svg>`,
  auth_wait: `<svg class="act-glyph" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>`,
  browser_handoff: `<svg class="act-glyph" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><rect x="3" y="4" width="18" height="16" rx="2.5"/><path d="M3 9h18M9 14l2.5 2.5L16 12"/></svg>`,
  task_recovery: `<svg class="act-glyph" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M4 12a8 8 0 0 1 13.7-5.6L20 8.5M20 4v4.5h-4.5"/><path d="M20 12a8 8 0 0 1-13.7 5.6L4 15.5M4 20v-4.5h4.5"/></svg>`,
  generic: `<svg class="act-glyph" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M3 12h4l3-7 4 14 3-7h4"/></svg>`,
  globe: `<svg class="act-glyph act-glyph-globe" viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><circle cx="12" cy="12" r="9"/><path d="M3.6 9h16.8M3.6 15h16.8M12 3a13 13 0 0 1 0 18M12 3a13 13 0 0 0 0 18"/></svg>`,
  chevron: `<svg class="act-chevron" viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="m6 9 6 6 6-6"/></svg>`,
  external: `<svg class="act-glyph act-glyph-ext" viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M14 5h5v5M10 14 19 5M19 14v4a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h4"/></svg>`,
  dot: `<svg class="act-glyph act-glyph-dot" viewBox="0 0 24 24" width="14" height="14" fill="currentColor" aria-hidden="true" focusable="false"><circle cx="12" cy="12" r="3.5"/></svg>`,
});

export function getTypeIconMarkup(type) {
  return TYPE_ICON_MARKUP[type] || TYPE_ICON_MARKUP.generic;
}

export function getStatusIconMarkup(status) {
  return STATUS_ICON_MARKUP[status] || STATUS_ICON_MARKUP.unknown;
}

export { SVG_NS };
