class MonoPcm extends AudioWorkletProcessor {
  constructor() {
    super();
    this.frame = new Int16Array(Math.round(sampleRate / 50));
    this.position = 0;
  }
  process(inputs) {
    for (const sample of inputs[0]?.[0] || []) {
      this.frame[this.position++] = Math.round(Math.max(-1, Math.min(1, sample)) * 32767);
      if (this.position === this.frame.length) {
        this.port.postMessage(this.frame, [this.frame.buffer]);
        this.frame = new Int16Array(this.position);
        this.position = 0;
      }
    }
    return true;
  }
}
registerProcessor("mono-pcm", MonoPcm);
