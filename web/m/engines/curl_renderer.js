/**
 * True Page-Curl Canvas Renderer.
 * Directly draws PageLayout text/lines onto 2x/3x DPR offscreen Canvas via fillText.
 * Strictly no DOM screenshots or svg foreignObject.
 * Zero-dependency ES Module.
 */

export function createCurlRenderer(canvasEl) {
  let dpr = Math.min(3, Math.max(1, (typeof window !== 'undefined' && window.devicePixelRatio) || 1));
  let ctx = canvasEl ? canvasEl.getContext('2d') : null;
  let rafId = null;

  const ensureSize = (width, height) => {
    if (!canvasEl) return;
    dpr = Math.min(3, Math.max(1, (typeof window !== 'undefined' && window.devicePixelRatio) || 1));
    const targetW = Math.round(width * dpr);
    const targetH = Math.round(height * dpr);
    if (canvasEl.width !== targetW || canvasEl.height !== targetH) {
      canvasEl.width = targetW;
      canvasEl.height = targetH;
      canvasEl.style.width = `${width}px`;
      canvasEl.style.height = `${height}px`;
    }
    ctx = canvasEl.getContext('2d');
  };

  /**
   * Render a PageLayout directly onto an offscreen canvas with crisp fillText.
   * @param {object} pageLayout
   * @param {object} themeStyle
   * @returns {HTMLCanvasElement}
   */
  const renderPageToOffscreen = (pageLayout, themeStyle = {}) => {
    const width = themeStyle.width || 390;
    const height = themeStyle.height || 760;
    const bgColor = themeStyle.bgColor || '#f7f3e8';
    const textColor = themeStyle.textColor || '#2c2620';
    const fontSize = themeStyle.fontSize || 18;
    const headingFontSize = themeStyle.headingFontSize || Math.round(fontSize * 1.25);
    const fontFamily = themeStyle.fontFamily || 'system-ui, -apple-system, sans-serif';

    const offscreen = document.createElement('canvas');
    offscreen.width = Math.round(width * dpr);
    offscreen.height = Math.round(height * dpr);
    const octx = offscreen.getContext('2d');
    octx.setTransform(dpr, 0, 0, dpr, 0, 0);

    // Background
    octx.fillStyle = bgColor;
    octx.fillRect(0, 0, width, height);

    // Placeholder boxes for images if present
    if (pageLayout && Array.isArray(pageLayout.images)) {
      for (const img of pageLayout.images) {
        octx.fillStyle = 'rgba(128,128,128,0.12)';
        octx.fillRect(img.x, img.y, img.width, img.height);
        octx.strokeStyle = 'rgba(128,128,128,0.28)';
        octx.lineWidth = 1;
        octx.strokeRect(img.x, img.y, img.width, img.height);
      }
    }

    // Text lines
    octx.textBaseline = 'top';
    octx.fillStyle = textColor;
    const lines = (pageLayout && pageLayout.lines) || [];

    for (let i = 0; i < lines.length; i++) {
      const ln = lines[i];
      if (ln.isHeading) {
        octx.font = `600 ${headingFontSize}px ${fontFamily}`;
      } else {
        octx.font = `${fontSize}px ${fontFamily}`;
      }
      if (ln.isQuote) {
        octx.fillStyle = 'rgba(128,128,128,0.45)';
        octx.fillRect(ln.x - fontSize * 0.65, ln.y + 2, 3, fontSize * 1.15);
        octx.fillStyle = textColor;
      }
      octx.fillText(ln.text, ln.x, ln.y);
    }

    return offscreen;
  };

  /**
   * Draw one realistic curl frame onto the visible canvas.
   * @param {HTMLCanvasElement} currentCanvas
   * @param {HTMLCanvasElement} nextCanvas
   * @param {{ x: number, y: number }} dragPoint
   * @param {{ width: number, height: number }} viewport
   * @param {'next'|'prev'} direction
   */
  const drawCurlFrame = (currentCanvas, nextCanvas, dragPoint, viewport, direction = 'next') => {
    if (!canvasEl || !viewport) return;
    const { width, height } = viewport;
    ensureSize(width, height);
    if (!ctx) return;

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);

    const foldX = Math.max(0, Math.min(width, dragPoint ? dragPoint.x : width));
    const curlWidth = Math.max(18, Math.min(110, (width - foldX) * 0.45));

    // Base layer: next page revealed underneath
    if (nextCanvas) {
      ctx.drawImage(nextCanvas, 0, 0, width, height);
    }

    // Clipped current page
    if (currentCanvas) {
      ctx.save();
      ctx.beginPath();
      if (direction === 'next') {
        ctx.moveTo(0, 0);
        ctx.lineTo(foldX, 0);
        ctx.quadraticCurveTo(foldX + curlWidth * 0.25, height * 0.5, foldX, height);
        ctx.lineTo(0, height);
      } else {
        ctx.moveTo(width, 0);
        ctx.lineTo(foldX, 0);
        ctx.quadraticCurveTo(foldX - curlWidth * 0.25, height * 0.5, foldX, height);
        ctx.lineTo(width, height);
      }
      ctx.closePath();
      ctx.clip();
      ctx.drawImage(currentCanvas, 0, 0, width, height);
      ctx.restore();
    }

    // Fold back-side highlight & shadow gradient
    ctx.save();
    const gradStart = direction === 'next' ? foldX - curlWidth : foldX;
    const gradEnd = direction === 'next' ? foldX + curlWidth * 0.5 : foldX + curlWidth;
    const grad = ctx.createLinearGradient(gradStart, 0, gradEnd, 0);
    if (direction === 'next') {
      grad.addColorStop(0, 'rgba(0,0,0,0)');
      grad.addColorStop(0.55, 'rgba(0,0,0,0.16)');
      grad.addColorStop(0.72, 'rgba(255,255,255,0.22)');
      grad.addColorStop(1, 'rgba(0,0,0,0.28)');
    } else {
      grad.addColorStop(0, 'rgba(0,0,0,0.28)');
      grad.addColorStop(0.28, 'rgba(255,255,255,0.22)');
      grad.addColorStop(0.45, 'rgba(0,0,0,0.16)');
      grad.addColorStop(1, 'rgba(0,0,0,0)');
    }
    ctx.fillStyle = grad;
    ctx.fillRect(
      Math.max(0, gradStart),
      0,
      Math.min(width, Math.abs(gradEnd - gradStart)),
      height
    );
    ctx.restore();
  };

  /**
   * Animate curl point smoothly using requestAnimationFrame.
   */
  const animateTo = (fromPoint, toPoint, durationMs = 240, onFrame = () => {}, onDone = () => {}) => {
    if (rafId !== null) {
      cancelAnimationFrame(rafId);
      rafId = null;
    }

    const startTime = performance.now();
    const fx = fromPoint.x;
    const fy = fromPoint.y;
    const tx = toPoint.x;
    const ty = toPoint.y;

    const step = (now) => {
      const elapsed = now - startTime;
      const t = Math.min(1, elapsed / Math.max(1, durationMs));
      const eased = 1 - Math.pow(1 - t, 3); // easeOutCubic
      onFrame({
        x: fx + (tx - fx) * eased,
        y: fy + (ty - fy) * eased,
      });

      if (t < 1) {
        rafId = requestAnimationFrame(step);
      } else {
        rafId = null;
        if (canvasEl) {
          canvasEl.style.display = 'none';
        }
        onDone();
      }
    };

    if (canvasEl) {
      canvasEl.style.display = 'block';
    }
    rafId = requestAnimationFrame(step);
  };

  const cancel = () => {
    if (rafId !== null) {
      cancelAnimationFrame(rafId);
      rafId = null;
    }
    if (canvasEl) {
      canvasEl.style.display = 'none';
    }
  };

  return {
    renderPageToOffscreen,
    drawCurlFrame,
    animateTo,
    cancel,
  };
}
