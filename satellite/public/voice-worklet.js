// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Microphone capture for voice calls. Runs on the audio thread: collects mono samples into
// ~40 ms frames, converts to PCM16 little-endian and posts each frame (transferred, no copy) to the page.
// Served from 'self' (a blob: worklet would be blocked by the CSP). Mirrors floatToPcm16 in src/voice.ts.

class MicCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.size = Math.round(sampleRate * 0.04);
    this.buf = new Float32Array(this.size);
    this.fill = 0;
  }

  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    for (let i = 0; i < ch.length; i++) {
      this.buf[this.fill++] = ch[i];
      if (this.fill === this.size) {
        const pcm = new Int16Array(this.size);
        for (let j = 0; j < this.size; j++) {
          const v = Math.max(-1, Math.min(1, this.buf[j]));
          pcm[j] = v < 0 ? Math.round(v * 0x8000) : Math.round(v * 0x7fff);
        }
        this.port.postMessage(pcm.buffer, [pcm.buffer]);
        this.fill = 0;
      }
    }
    return true;
  }
}

registerProcessor("mic-capture", MicCapture);
