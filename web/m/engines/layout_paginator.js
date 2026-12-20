/**
 * Offline Canvas Block AST Paginator for /m reader.
 * Zero-dependency ES Module.
 */

export const LINE_START_FORBIDDEN = new Set(
  Array.from('，。！？、；：》」』】）〉…—·,.;:!?)]}')
);

export const LINE_END_FORBIDDEN = new Set(
  Array.from('《「『【（〈([{')
);

let _measureCanvas = null;
let _measureCtx = null;
const _fontWidthCache = new Map();

function getMeasureContext(fontKey) {
  if (!_measureCtx) {
    if (typeof document !== 'undefined' && typeof document.createElement === 'function') {
      _measureCanvas = document.createElement('canvas');
      _measureCtx = _measureCanvas.getContext('2d');
    } else if (typeof OffscreenCanvas !== 'undefined') {
      _measureCanvas = new OffscreenCanvas(16, 16);
      _measureCtx = _measureCanvas.getContext('2d');
    }
  }
  if (_measureCtx) {
    _measureCtx.font = fontKey;
  }
  return _measureCtx;
}

function getCharCache(fontKey) {
  let cache = _fontWidthCache.get(fontKey);
  if (!cache) {
    cache = new Map();
    if (_fontWidthCache.size > 16) {
      const oldestKey = _fontWidthCache.keys().next().value;
      _fontWidthCache.delete(oldestKey);
    }
    _fontWidthCache.set(fontKey, cache);
  }
  return cache;
}

function measureCharWidth(ch, fontKey, fontSize) {
  const cache = getCharCache(fontKey);
  const cached = cache.get(ch);
  if (cached !== undefined) return cached;

  const ctx = getMeasureContext(fontKey);
  let w;
  if (ctx) {
    w = ctx.measureText(ch).width;
  } else {
    const code = ch.charCodeAt(0);
    w = code <= 0x7f ? fontSize * 0.55 : fontSize;
  }
  if (cache.size < 8192) {
    cache.set(ch, w);
  }
  return w;
}

function measureTextWidth(text, fontKey, fontSize) {
  let total = 0;
  for (let i = 0; i < text.length; i++) {
    total += measureCharWidth(text[i], fontKey, fontSize);
  }
  return total;
}

function normalizeForCompare(str) {
  return String(str || '')
    .replace(/[\s\u3000\p{P}\p{S}]+/gu, '')
    .toLowerCase();
}

function titleSimilarity(a, b) {
  const na = normalizeForCompare(a);
  const nb = normalizeForCompare(b);
  if (!na || !nb) return 0;
  if (na === nb) return 1;
  if (na.includes(nb) || nb.includes(na)) return 1;

  const setA = new Set(na);
  const setB = new Set(nb);
  let common = 0;
  for (const ch of setA) {
    if (setB.has(ch)) common++;
  }
  return (2 * common) / (setA.size + setB.size);
}

/**
 * Parse chapter text into Block AST.
 * @param {string} content
 * @param {string} chapterTitle
 * @param {{ stripDuplicateTitle?: boolean, hideImages?: boolean }} options
 * @returns {Array<{ type: 'heading'|'paragraph'|'image'|'quote', text?: string, url?: string, charStart: number, charEnd: number }>}
 */
export function parseContentToBlocks(content, chapterTitle = '', options = {}) {
  const { stripDuplicateTitle = true, hideImages = false } = options;
  const raw = String(content || '').replace(/\r\n/g, '\n').replace(/\r/g, '\n');
  const lines = raw.split('\n');
  const blocks = [];
  const imgRegex = /\[img\]([\s\S]*?)\[\/img\]/gi;

  let cursor = 0;
  let checkedFirstText = false;

  for (let i = 0; i < lines.length; i++) {
    const rawLine = lines[i];
    const lineStart = cursor;
    const lineEnd = lineStart + rawLine.length;
    cursor = lineEnd + 1;

    const trimmed = rawLine.replace(/^[\u3000 \t]+/, '').trimEnd();
    if (!trimmed) continue;

    // Check inline/block images
    imgRegex.lastIndex = 0;
    let match;
    let lastIdx = 0;
    let hasImg = false;

    while ((match = imgRegex.exec(trimmed)) !== null) {
      hasImg = true;
      const before = trimmed.slice(lastIdx, match.index).replace(/^[\u3000 \t]+/, '').trim();
      if (before) {
        blocks.push({
          type: before.startsWith('>') ? 'quote' : 'paragraph',
          text: before.startsWith('>') ? before.replace(/^>\s*/, '') : before,
          charStart: lineStart + lastIdx,
          charEnd: lineStart + match.index,
        });
      }
      const url = match[1].trim();
      if (!hideImages && url) {
        blocks.push({
          type: 'image',
          url,
          charStart: lineStart + match.index,
          charEnd: lineStart + match.index + match[0].length,
        });
      }
      lastIdx = match.index + match[0].length;
    }

    if (hasImg) {
      const after = trimmed.slice(lastIdx).replace(/^[\u3000 \t]+/, '').trim();
      if (after) {
        blocks.push({
          type: after.startsWith('>') ? 'quote' : 'paragraph',
          text: after.startsWith('>') ? after.replace(/^>\s*/, '') : after,
          charStart: lineStart + lastIdx,
          charEnd: lineEnd,
        });
      }
      continue;
    }

    if (!checkedFirstText) {
      checkedFirstText = true;
      if (stripDuplicateTitle && chapterTitle && titleSimilarity(trimmed, chapterTitle) >= 0.8) {
        continue;
      }
    }

    if (trimmed.startsWith('#')) {
      blocks.push({
        type: 'heading',
        text: trimmed.replace(/^#+\s*/, ''),
        charStart: lineStart,
        charEnd: lineEnd,
      });
    } else if (trimmed.startsWith('>')) {
      blocks.push({
        type: 'quote',
        text: trimmed.replace(/^>\s*/, ''),
        charStart: lineStart,
        charEnd: lineEnd,
      });
    } else {
      blocks.push({
        type: 'paragraph',
        text: trimmed,
        charStart: lineStart,
        charEnd: lineEnd,
      });
    }
  }

  return blocks;
}

function isAsciiWordChar(ch) {
  return ch !== undefined && /[A-Za-z0-9'-]/.test(ch);
}

/**
 * Tokenize a paragraph into atomic pieces for wrapping (ASCII words kept intact where possible).
 */
function tokenizeForWrap(text) {
  const tokens = [];
  let i = 0;
  while (i < text.length) {
    const ch = text[i];
    if (isAsciiWordChar(ch)) {
      let j = i + 1;
      while (j < text.length && isAsciiWordChar(text[j])) j++;
      tokens.push({ text: text.slice(i, j), start: i, end: j, isWord: true });
      i = j;
    } else {
      tokens.push({ text: ch, start: i, end: i + 1, isWord: false });
      i++;
    }
  }
  return tokens;
}

function wrapBlockLines(text, maxWidth, fontKey, fontSize, indentPx, isHeading) {
  const lines = [];
  if (!text) return lines;

  const tokens = tokenizeForWrap(text);
  let lineText = '';
  let lineWidth = 0;
  let lineStartOffset = 0;
  let isFirstLine = true;

  const currentMaxWidth = () => (isFirstLine ? Math.max(fontSize * 2, maxWidth - indentPx) : maxWidth);

  const flushLine = (endOffset, justify) => {
    lines.push({
      text: lineText,
      width: lineWidth,
      justify,
      startOffset: lineStartOffset,
      endOffset,
      isFirstLine,
      isHeading,
    });
    isFirstLine = false;
    lineText = '';
    lineWidth = 0;
    lineStartOffset = endOffset;
  };

  let idx = 0;
  while (idx < tokens.length) {
    const tok = tokens[idx];
    const tokW = measureTextWidth(tok.text, fontKey, fontSize);
    const limit = currentMaxWidth();

    if (lineText.length === 0) {
      // Single oversized word: split by char
      if (tok.isWord && tokW > limit) {
        let charIdx = 0;
        let subStart = tok.start;
        while (charIdx < tok.text.length) {
          const c = tok.text[charIdx];
          const cw = measureCharWidth(c, fontKey, fontSize);
          if (lineText.length > 0 && lineWidth + cw > currentMaxWidth()) {
            flushLine(subStart + charIdx, false);
          }
          lineText += c;
          lineWidth += cw;
          charIdx++;
        }
        idx++;
        continue;
      }
      lineText = tok.text;
      lineWidth = tokW;
      lineStartOffset = tok.start;
      idx++;
      continue;
    }

    if (lineWidth + tokW <= limit) {
      lineText += tok.text;
      lineWidth += tokW;
      idx++;
      continue;
    }

    // Overflow: apply Chinese kinsoku rules
    const nextChar = tok.text[0];
    const lastChar = lineText[lineText.length - 1];

    if (LINE_START_FORBIDDEN.has(nextChar)) {
      // Pull forbidden line-start punctuation onto current line if reasonable,
      // otherwise hang it slightly to avoid starting the next line with it.
      lineText += tok.text;
      lineWidth += tokW;
      idx++;
      flushLine(tok.end, false);
      continue;
    }

    if (LINE_END_FORBIDDEN.has(lastChar) && lineText.length > 1) {
      // Move forbidden line-end opening punctuation to next line
      const moved = lineText[lineText.length - 1];
      const movedW = measureCharWidth(moved, fontKey, fontSize);
      lineText = lineText.slice(0, -1);
      lineWidth = Math.max(0, lineWidth - movedW);
      const splitOffset = tok.start - 1;
      flushLine(splitOffset, !isHeading);
      lineText = moved;
      lineWidth = movedW;
      lineStartOffset = splitOffset;
      continue;
    }

    flushLine(tok.start, !isHeading);
    // Avoid leading space on wrapped lines
    if (tok.text === ' ') {
      idx++;
      lineStartOffset = idx < tokens.length ? tokens[idx].start : tok.end;
    }
  }

  if (lineText.length > 0) {
    flushLine(text.length, false);
  }

  return lines;
}

/**
 * Paginate Block AST into exact PageLayout array.
 * @param {Array} blocks
 * @param {object} viewportConfig
 * @returns {Array<{ pageIndex: number, lines: Array, images: Array, charStart: number, charEnd: number, hasRichBlocks: boolean }>}
 */
export function paginateChapter(blocks, viewportConfig = {}) {
  const {
    width = 390,
    height = 760,
    paddingX = 20,
    paddingY = 24,
    fontSize = 18,
    lineHeight = 1.75,
    fontFamily = 'system-ui, -apple-system, sans-serif',
    paragraphSpacing = Math.round(fontSize * 0.6),
    indentEm = 2,
  } = viewportConfig;

  const contentWidth = Math.max(120, width - paddingX * 2);
  const contentHeight = Math.max(160, height - paddingY * 2);
  const lineStep = fontSize * lineHeight;
  const bodyFontKey = `${fontSize}px ${fontFamily}`;
  const headingFontSize = Math.round(fontSize * 1.25);
  const headingFontKey = `600 ${headingFontSize}px ${fontFamily}`;
  const headingStep = headingFontSize * Math.min(1.6, lineHeight);
  const indentPx = fontSize * indentEm;

  const pages = [];
  let currentPage = {
    pageIndex: 0,
    lines: [],
    images: [],
    charStart: blocks.length ? blocks[0].charStart : 0,
    charEnd: blocks.length ? blocks[0].charStart : 0,
    hasRichBlocks: false,
  };
  let y = paddingY;

  const pushPage = (nextCharStart) => {
    if (currentPage.lines.length > 0 || currentPage.images.length > 0) {
      pages.push(currentPage);
    }
    currentPage = {
      pageIndex: pages.length,
      lines: [],
      images: [],
      charStart: nextCharStart,
      charEnd: nextCharStart,
      hasRichBlocks: false,
    };
    y = paddingY;
  };

  for (let bIdx = 0; bIdx < blocks.length; bIdx++) {
    const block = blocks[bIdx];

    if (block.type === 'image') {
      const imgHeight = Math.min(240, contentHeight * 0.45);
      if (y + imgHeight > paddingY + contentHeight && (currentPage.lines.length > 0 || currentPage.images.length > 0)) {
        pushPage(block.charStart);
      }
      currentPage.images.push({
        url: block.url,
        x: paddingX,
        y,
        width: contentWidth,
        height: imgHeight,
        blockIndex: bIdx,
        charStart: block.charStart,
        charEnd: block.charEnd,
      });
      currentPage.hasRichBlocks = true;
      currentPage.charEnd = Math.max(currentPage.charEnd, block.charEnd);
      y += imgHeight + paragraphSpacing;
      continue;
    }

    const isHeading = block.type === 'heading';
    const isQuote = block.type === 'quote';
    const activeFontKey = isHeading ? headingFontKey : bodyFontKey;
    const activeFontSize = isHeading ? headingFontSize : fontSize;
    const activeStep = isHeading ? headingStep : lineStep;
    const blockIndent = isHeading || isQuote ? 0 : indentPx;
    const blockX = isQuote ? paddingX + fontSize : paddingX;
    const blockMaxW = isQuote ? Math.max(80, contentWidth - fontSize) : contentWidth;

    const wrapped = wrapBlockLines(
      block.text || '',
      blockMaxW,
      activeFontKey,
      activeFontSize,
      blockIndent,
      isHeading
    );

    if (isQuote) {
      currentPage.hasRichBlocks = true;
    }

    for (let lIdx = 0; lIdx < wrapped.length; lIdx++) {
      const ln = wrapped[lIdx];
      if (y + activeStep > paddingY + contentHeight && (currentPage.lines.length > 0 || currentPage.images.length > 0)) {
        pushPage(block.charStart + ln.startOffset);
      }

      const lineCharStart = block.charStart + ln.startOffset;
      const lineCharEnd = block.charStart + ln.endOffset;

      if (currentPage.lines.length === 0 && currentPage.images.length === 0) {
        currentPage.charStart = lineCharStart;
      }

      currentPage.lines.push({
        text: ln.text,
        x: blockX + (ln.isFirstLine ? blockIndent : 0),
        y,
        width: ln.width,
        justify: ln.justify,
        blockIndex: bIdx,
        charStart: lineCharStart,
        charEnd: lineCharEnd,
        isHeading,
        isFirstLine: ln.isFirstLine,
        isQuote,
      });

      currentPage.charEnd = Math.max(currentPage.charEnd, lineCharEnd);
      y += activeStep;
    }

    y += paragraphSpacing;
  }

  if (currentPage.lines.length > 0 || currentPage.images.length > 0 || pages.length === 0) {
    pages.push(currentPage);
  }

  return pages;
}

/**
 * Find page index containing a character offset so relayout never jumps screens.
 * @param {Array} pages
 * @param {number} charOffset
 * @returns {number}
 */
export function findPageByCharOffset(pages, charOffset) {
  if (!Array.isArray(pages) || pages.length === 0) return 0;
  const target = Number(charOffset) || 0;
  if (target <= pages[0].charStart) return 0;

  let low = 0;
  let high = pages.length - 1;
  while (low <= high) {
    const mid = (low + high) >> 1;
    const p = pages[mid];
    if (target < p.charStart) {
      high = mid - 1;
    } else if (target > p.charEnd) {
      low = mid + 1;
    } else {
      return mid;
    }
  }
  return Math.max(0, Math.min(pages.length - 1, low));
}
