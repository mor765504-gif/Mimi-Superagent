// IC01-IC03: VSCode Icons File-Type & Folder Registry + Local Resolver
// Uses pinned vscode-icons/vscode-icons@2d4a25b81f6447e3ba471f1b158bd04b8a0fb465 (MIT)
// with Lucide system fallbacks (/web/assets/icons/system/file.svg & folder.svg).

import { escAttr } from './sanitize.js';

export const VSCODE_ICONS_COMMIT = '2d4a25b81f6447e3ba471f1b158bd04b8a0fb465';
export const LUCIDE_FILETYPE_FALLBACK = '/web/assets/icons/system/file.svg';
export const LUCIDE_FOLDER_FALLBACK = '/web/assets/icons/system/folder.svg';
export const LUCIDE_FOLDER_OPEN_FALLBACK = '/web/assets/icons/system/folder-open.svg';

export const FILETYPE_REGISTRY = Object.freeze({
  pdf: { file: 'pdf.svg', upstreamFilename: 'file_type_pdf.svg', label: 'PDF' },
  markdown: { file: 'markdown.svg', upstreamFilename: 'file_type_markdown.svg', label: 'Markdown' },
  text: { file: 'text.svg', upstreamFilename: 'file_type_text.svg', label: 'Text' },
  json: { file: 'json.svg', upstreamFilename: 'file_type_json.svg', label: 'JSON' },
  yaml: { file: 'yaml.svg', upstreamFilename: 'file_type_yaml.svg', label: 'YAML' },
  toml: { file: 'toml.svg', upstreamFilename: 'file_type_toml.svg', label: 'TOML' },
  xml: { file: 'xml.svg', upstreamFilename: 'file_type_xml.svg', label: 'XML' },
  csv: { file: 'csv.svg', upstreamFilename: 'file_type_csv.svg', label: 'CSV' },
  excel: { file: 'excel.svg', upstreamFilename: 'file_type_excel.svg', label: 'Spreadsheet' },
  word: { file: 'word.svg', upstreamFilename: 'file_type_word.svg', label: 'Word Document' },
  powerpoint: { file: 'powerpoint.svg', upstreamFilename: 'file_type_powerpoint.svg', label: 'Presentation' },
  python: { file: 'python.svg', upstreamFilename: 'file_type_python.svg', label: 'Python' },
  javascript: { file: 'javascript.svg', upstreamFilename: 'file_type_js.svg', label: 'JavaScript' },
  typescript: { file: 'typescript.svg', upstreamFilename: 'file_type_typescript.svg', label: 'TypeScript' },
  react: { file: 'react.svg', upstreamFilename: 'file_type_reactjs.svg', label: 'React' },
  html: { file: 'html.svg', upstreamFilename: 'file_type_html.svg', label: 'HTML' },
  css: { file: 'css.svg', upstreamFilename: 'file_type_css.svg', label: 'CSS' },
  swift: { file: 'swift.svg', upstreamFilename: 'file_type_swift.svg', label: 'Swift' },
  kotlin: { file: 'kotlin.svg', upstreamFilename: 'file_type_kotlin.svg', label: 'Kotlin' },
  go: { file: 'go.svg', upstreamFilename: 'file_type_go.svg', label: 'Go' },
  rust: { file: 'rust.svg', upstreamFilename: 'file_type_rust.svg', label: 'Rust' },
  java: { file: 'java.svg', upstreamFilename: 'file_type_java.svg', label: 'Java' },
  c: { file: 'c.svg', upstreamFilename: 'file_type_c.svg', label: 'C' },
  cpp: { file: 'cpp.svg', upstreamFilename: 'file_type_cpp.svg', label: 'C++' },
  shell: { file: 'shell.svg', upstreamFilename: 'file_type_shell.svg', label: 'Shell Script' },
  sql: { file: 'sql.svg', upstreamFilename: 'file_type_sql.svg', label: 'SQL' },
  archive: { file: 'archive.svg', upstreamFilename: 'file_type_zip.svg', label: 'Archive' },
  image: { file: 'image.svg', upstreamFilename: 'file_type_image.svg', label: 'Image' },
  svg: { file: 'svg.svg', upstreamFilename: 'file_type_svg.svg', label: 'SVG' },
  audio: { file: 'audio.svg', upstreamFilename: 'file_type_audio.svg', label: 'Audio' },
  video: { file: 'video.svg', upstreamFilename: 'file_type_video.svg', label: 'Video' },
  epub: { file: 'epub.svg', upstreamFilename: 'file_type_epub.svg', label: 'EPUB' },
  font: { file: 'font.svg', upstreamFilename: 'file_type_font.svg', label: 'Font' },
  folder: { file: 'folder.svg', upstreamFilename: 'default_folder.svg', label: 'Folder' },
  'folder-open': { file: 'folder-open.svg', upstreamFilename: 'default_folder_opened.svg', label: 'Open Folder' },
  'default-file': { file: 'default-file.svg', upstreamFilename: 'default_file.svg', label: 'File' },
});

export const EXTENSION_TO_FILETYPE = Object.freeze({
  pdf: 'pdf',
  md: 'markdown',
  markdown: 'markdown',
  mdx: 'markdown',
  txt: 'text',
  log: 'text',
  srt: 'text',
  vtt: 'text',
  env: 'text',
  ini: 'text',
  conf: 'text',
  json: 'json',
  jsonl: 'json',
  jsonc: 'json',
  yaml: 'yaml',
  yml: 'yaml',
  toml: 'toml',
  xml: 'xml',
  xsl: 'xml',
  xsd: 'xml',
  plist: 'xml',
  csv: 'csv',
  tsv: 'csv',
  xls: 'excel',
  xlsx: 'excel',
  xlsm: 'excel',
  doc: 'word',
  docx: 'word',
  ppt: 'powerpoint',
  pptx: 'powerpoint',
  py: 'python',
  pyi: 'python',
  pyw: 'python',
  js: 'javascript',
  mjs: 'javascript',
  cjs: 'javascript',
  ts: 'typescript',
  mts: 'typescript',
  cts: 'typescript',
  jsx: 'react',
  tsx: 'react',
  html: 'html',
  htm: 'html',
  css: 'css',
  scss: 'css',
  less: 'css',
  swift: 'swift',
  kt: 'kotlin',
  kts: 'kotlin',
  go: 'go',
  rs: 'rust',
  java: 'java',
  c: 'c',
  h: 'c',
  cpp: 'cpp',
  cc: 'cpp',
  cxx: 'cpp',
  hpp: 'cpp',
  sh: 'shell',
  bash: 'shell',
  zsh: 'shell',
  fish: 'shell',
  sql: 'sql',
  zip: 'archive',
  tar: 'archive',
  'tar.gz': 'archive',
  'tar.bz2': 'archive',
  'tar.xz': 'archive',
  tgz: 'archive',
  gz: 'archive',
  bz2: 'archive',
  xz: 'archive',
  zst: 'archive',
  '7z': 'archive',
  rar: 'archive',
  jar: 'archive',
  png: 'image',
  jpg: 'image',
  jpeg: 'image',
  gif: 'image',
  webp: 'image',
  avif: 'image',
  ico: 'image',
  bmp: 'image',
  tif: 'image',
  tiff: 'image',
  heic: 'image',
  heif: 'image',
  svg: 'svg',
  mp3: 'audio',
  wav: 'audio',
  flac: 'audio',
  ogg: 'audio',
  m4a: 'audio',
  aac: 'audio',
  opus: 'audio',
  weba: 'audio',
  mp4: 'video',
  mov: 'video',
  webm: 'video',
  m4v: 'video',
  mkv: 'video',
  avi: 'video',
  epub: 'epub',
  ttf: 'font',
  otf: 'font',
  woff: 'font',
  woff2: 'font',
});

export const MIME_TO_FILETYPE = Object.freeze({
  'application/pdf': 'pdf',
  'text/markdown': 'markdown',
  'text/x-markdown': 'markdown',
  'text/plain': 'text',
  'application/json': 'json',
  'application/x-ndjson': 'json',
  'application/yaml': 'yaml',
  'text/yaml': 'yaml',
  'text/x-yaml': 'yaml',
  'application/toml': 'toml',
  'text/toml': 'toml',
  'application/xml': 'xml',
  'text/xml': 'xml',
  'text/csv': 'csv',
  'text/tab-separated-values': 'csv',
  'application/vnd.ms-excel': 'excel',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': 'excel',
  'application/msword': 'word',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': 'word',
  'application/vnd.ms-powerpoint': 'powerpoint',
  'application/vnd.openxmlformats-officedocument.presentationml.presentation': 'powerpoint',
  'text/x-python': 'python',
  'application/x-python-code': 'python',
  'text/javascript': 'javascript',
  'application/javascript': 'javascript',
  'text/typescript': 'typescript',
  'application/typescript': 'typescript',
  'text/html': 'html',
  'text/css': 'css',
  'text/x-shellscript': 'shell',
  'application/x-sh': 'shell',
  'application/sql': 'sql',
  'text/x-sql': 'sql',
  'application/zip': 'archive',
  'application/x-zip-compressed': 'archive',
  'application/x-tar': 'archive',
  'application/gzip': 'archive',
  'application/x-7z-compressed': 'archive',
  'application/vnd.rar': 'archive',
  'image/svg+xml': 'svg',
  'application/epub+zip': 'epub',
});

function matchByMime(mimeRaw) {
  const mime = String(mimeRaw || '').split(';', 1)[0].trim().toLowerCase();
  if (!mime) return null;
  if (Object.hasOwn(MIME_TO_FILETYPE, mime)) return MIME_TO_FILETYPE[mime];
  if (mime.endsWith('+json')) return 'json';
  if (mime.endsWith('+xml')) return 'xml';
  if (mime.startsWith('image/')) return 'image';
  if (mime.startsWith('audio/')) return 'audio';
  if (mime.startsWith('video/')) return 'video';
  if (mime.startsWith('font/')) return 'font';
  return null;
}

function matchByFilenameOrExt(raw) {
  const cleaned = String(raw || '').trim().replaceAll('\\', '/').toLowerCase();
  if (!cleaned) return null;
  const base = cleaned.slice(cleaned.lastIndexOf('/') + 1);
  if (!base) return null;
  if (Object.hasOwn(FILETYPE_REGISTRY, base)) return base;
  const noLeadingDot = base.startsWith('.') ? base.slice(1) : base;
  if (!base.includes('.') && Object.hasOwn(EXTENSION_TO_FILETYPE, noLeadingDot)) {
    return EXTENSION_TO_FILETYPE[noLeadingDot];
  }
  if (base.startsWith('.') && !base.slice(1).includes('.') && Object.hasOwn(EXTENSION_TO_FILETYPE, noLeadingDot)) {
    return EXTENSION_TO_FILETYPE[noLeadingDot];
  }
  const parts = base.split('.');
  if (parts.length >= 3) {
    const compound = `${parts[parts.length - 2]}.${parts[parts.length - 1]}`;
    if (Object.hasOwn(EXTENSION_TO_FILETYPE, compound)) return EXTENSION_TO_FILETYPE[compound];
  }
  if (parts.length >= 2) {
    const ext = parts[parts.length - 1];
    if (Object.hasOwn(EXTENSION_TO_FILETYPE, ext)) return EXTENSION_TO_FILETYPE[ext];
  }
  return null;
}

/**
 * Resolve a file-type or folder icon from a filename, extension, or MIME type.
 * Returns `/web/assets/icons/filetype/<file>` plus the corresponding Lucide fallback path.
 */
export function resolveFileTypeIcon(filenameOrExtOrMime, options = {}) {
  const isDirectory = Boolean(
    options.isDirectory ||
    options.kind === 'directory' ||
    options.kind === 'folder' ||
    filenameOrExtOrMime === 'folder' ||
    filenameOrExtOrMime === 'folder-open'
  );
  if (isDirectory) {
    const open = Boolean(options.open || filenameOrExtOrMime === 'folder-open');
    const id = open ? 'folder-open' : 'folder';
    const entry = FILETYPE_REGISTRY[id];
    const fallbackSrc = open ? LUCIDE_FOLDER_OPEN_FALLBACK : LUCIDE_FOLDER_FALLBACK;
    return {
      id,
      src: `/web/assets/icons/filetype/${entry.file}`,
      fallbackSrc,
      inlineSvg: null,
      alt: options.alt ?? entry.label,
      label: entry.label,
      source: 'filetype_local',
      brandHit: false,
      genericFallback: false,
      brandColorPreserved: true,
      monochrome: false,
      upstream: `vscode-icons/vscode-icons@${VSCODE_ICONS_COMMIT}`,
      upstreamFilename: entry.upstreamFilename,
    };
  }

  const raw = String(filenameOrExtOrMime || '').trim();
  const mimeFirst = raw.includes('/') && !raw.includes('.');
  const key =
    (mimeFirst ? matchByMime(raw) : null) ||
    matchByFilenameOrExt(raw) ||
    matchByMime(options.mime) ||
    matchByMime(raw) ||
    'default-file';

  const entry = FILETYPE_REGISTRY[key] || FILETYPE_REGISTRY['default-file'];
  return {
    id: key,
    src: `/web/assets/icons/filetype/${entry.file}`,
    fallbackSrc: LUCIDE_FILETYPE_FALLBACK,
    inlineSvg: null,
    alt: options.alt ?? entry.label,
    label: entry.label,
    source: 'filetype_local',
    brandHit: false,
    genericFallback: key === 'default-file',
    brandColorPreserved: true,
    monochrome: false,
    upstream: `vscode-icons/vscode-icons@${VSCODE_ICONS_COMMIT}`,
    upstreamFilename: entry.upstreamFilename,
  };
}

/**
 * Render an <img> tag for a resolved VSCode file-type / folder icon with Lucide fallback.
 */
export function renderFileTypeIconHTML(filenameOrExtOrMime, options = {}) {
  const size = Number.isFinite(options.size) && options.size > 0 ? Math.round(options.size) : 16;
  const resolved = resolveFileTypeIcon(filenameOrExtOrMime, options);
  const extraClass = options.className ? ` ${escAttr(options.className)}` : '';
  const ariaHidden = options.ariaHidden === true ? ' aria-hidden="true"' : '';
  const alt = options.ariaHidden === true ? '' : resolved.alt;
  return `<img class="mimi-icon mimi-filetype-icon${extraClass}" src="${escAttr(resolved.src)}" alt="${escAttr(alt)}" width="${size}" height="${size}" loading="lazy" decoding="async" data-icon-id="${escAttr(resolved.id)}" data-icon-source="${escAttr(resolved.source)}" data-filetype-id="${escAttr(resolved.id)}" data-fallback-src="${escAttr(resolved.fallbackSrc)}" data-brand-hit="false" data-generic-fallback="${resolved.genericFallback ? 'true' : 'false'}" data-brand-color="true"${ariaHidden} />`;
}
