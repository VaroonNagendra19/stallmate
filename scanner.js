let libraryRequest;

function loadDecoder() {
  if (globalThis.ZXing) return Promise.resolve(globalThis.ZXing);
  libraryRequest ??= new Promise((resolve, reject) => {
    const script = document.createElement('script');
    script.src = new URL('./node_modules/@zxing/library/umd/index.min.js', import.meta.url).href;
    script.onload = () => globalThis.ZXing ? resolve(globalThis.ZXing) : reject(new Error('Barcode decoder unavailable.'));
    script.onerror = () => reject(new Error('The barcode reader is not saved on this device yet. Connect to the internet once, or type the barcode in the search box.'));
    document.head.append(script);
  }).catch(error => {
    libraryRequest = undefined;
    throw error;
  });
  return libraryRequest;
}

const FORMATS = ['ean_13', 'ean_8', 'upc_a', 'upc_e', 'code_128', 'code_39'];

/** The phone's own barcode reader, where it has one for every kind of barcode used here. */
async function nativeDecoder() {
  if (typeof globalThis.BarcodeDetector !== 'function') return undefined;
  try {
    const supported = await BarcodeDetector.getSupportedFormats();
    if (!FORMATS.every(format => supported.includes(format))) return undefined;
    const detector = new BarcodeDetector({ formats: FORMATS });
    return async video => (await detector.detect(video))[0]?.rawValue;
  } catch {
    return undefined;
  }
}

/** The reader that comes with the POS and works without a connection. */
async function softwareDecoder() {
  const ZXing = await loadDecoder();
  const canvas = document.createElement('canvas');
  const context = canvas.getContext('2d', { willReadFrequently: true });
  if (!context) throw new Error('Barcode scanning is unavailable in this browser.');
  const reader = new ZXing.MultiFormatReader();
  reader.setHints(new Map([[ZXing.DecodeHintType.POSSIBLE_FORMATS, FORMATS.map(format => ZXing.BarcodeFormat[format.toUpperCase()])]]));
  return source => {
    const size = { width: source.videoWidth ?? source.width, height: source.videoHeight ?? source.height };
    const scale = Math.min(1, 960 / Math.max(size.width, size.height));
    const width = Math.max(1, Math.round(size.width * scale));
    const height = Math.max(1, Math.round(size.height * scale));
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    context.drawImage(source, 0, 0, width, height);
    const rgba = context.getImageData(0, 0, width, height).data;
    const gray = new Uint8ClampedArray(width * height);
    for (let index = 0; index < gray.length; index++) {
      gray[index] = (rgba[index * 4] + 2 * rgba[index * 4 + 1] + rgba[index * 4 + 2]) >> 2;
    }
    try {
      return reader.decodeWithState(new ZXing.BinaryBitmap(new ZXing.HybridBinarizer(new ZXing.RGBLuminanceSource(gray, width, height)))).getText();
    } catch (error) {
      if (!(error instanceof ZXing.NotFoundException)) throw error;
    }
  };
}

async function frameDecoder() {
  let native = await nativeDecoder();
  if (!native) return softwareDecoder();
  let software;
  let empty = 0;
  return async video => {
    if (native) {
      try {
        const found = await native(video);
        if (found) return found;
      } catch {
        native = undefined; // some phones offer a reader that does not work without a connection
      }
    }
    // The phone's reader may find nothing at all, so the POS's own one also looks now and then.
    if (native && ++empty % 4) return undefined;
    software ??= await softwareDecoder();
    return software(video);
  };
}

/** Draws a barcode and reads it with the POS's own reader, to prove that scanning works without a connection. */
export async function testBarcodeReader() {
  // EAN-13 5901234123457
  const bars = '00000000000010100010110100111011001100100110111101001110101010110011011011001000010101110010011101000100101000000000000';
  const canvas = document.createElement('canvas');
  canvas.width = bars.length * 4;
  canvas.height = 120;
  const context = canvas.getContext('2d');
  context.fillStyle = '#fff';
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.fillStyle = '#000';
  for (const [index, bar] of [...bars].entries()) if (bar === '1') context.fillRect(index * 4, 0, 4, canvas.height);
  const read = (await softwareDecoder())(canvas);
  if (read !== '5901234123457') throw new Error('The barcode reader did not read the test barcode.');
}

function cameraError(error) {
  switch (error.name) {
    case 'NotAllowedError': case 'SecurityError': return 'The camera is blocked for this site. Allow it in your browser settings, or type the name or barcode in the search box.';
    case 'NotFoundError': return 'No camera was found. Type the name or barcode in the search box.';
    case 'NotReadableError': return 'Another app is using the camera. Close it and try again, or type the name or barcode in the search box.';
    default: return error.message || 'Could not start the camera. Type the name or barcode in the search box.';
  }
}

// Options for other kinds of scanning: a hint, and a function that prepares the frame decoder.
export function createScanner(dialog, onBarcode, { hint = 'Hold one product barcode in view.', prepare = frameDecoder } = {}) {
  const video = dialog.querySelector('video');
  const status = dialog.querySelector('[role=status]');
  let current;
  function stop() {
    if (!current) return;
    clearTimeout(current.timer);
    current.stream?.getTracks().forEach(track => track.stop());
    current = undefined;
    video.srcObject = null;
  }
  function close() {
    stop();
    if (dialog.open) dialog.close();
  }
  dialog.addEventListener('close', () => { if (!dialog.open) stop(); });
  dialog.addEventListener('cancel', stop);
  window.addEventListener('pagehide', close);
  document.addEventListener('visibilitychange', () => { if (document.hidden) close(); });
  dialog.querySelector('button').addEventListener('click', close);

  return async function scan() {
    if (dialog.open) return;
    const session = {};
    current = session;
    video.hidden = true;
    status.textContent = 'Starting camera…';
    dialog.showModal();
    try {
      if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
        throw new Error('Open the POS over HTTPS to use your phone camera. You can type the barcode in the search box.');
      }
      const decode = await prepare();
      if (current !== session) return;
      const stream = await navigator.mediaDevices.getUserMedia({ audio: false, video: { facingMode: { ideal: 'environment' }, width: { ideal: 1280 }, height: { ideal: 720 } } });
      if (current !== session) {
        stream.getTracks().forEach(track => track.stop());
        return;
      }
      session.stream = stream;
      video.srcObject = stream;
      video.hidden = false;
      await video.play();
      if (current !== session) return;
      status.textContent = hint;
      const tick = async () => {
        if (current !== session) return;
        try {
          const barcode = video.readyState >= 2 ? await decode(video, () => current === session) : undefined;
          if (current !== session) return;
          if (barcode) {
            close();
            onBarcode(barcode);
          } else {
            session.timer = setTimeout(tick, 160);
          }
        } catch (error) {
          if (current !== session) return;
          stop();
          video.hidden = true;
          status.textContent = cameraError(error);
        }
      };
      await tick();
    } catch (error) {
      if (current !== session) return;
      stop();
      video.hidden = true;
      status.textContent = cameraError(error);
    }
  };
}
