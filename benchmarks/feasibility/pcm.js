class ProbePCM extends AudioWorkletProcessor {
  constructor() {
    super();
    this.count = 0;
  }
  process(inputs) {
    const mono = inputs[0][0];
    if (mono && this.count++ < 250) {
      this.port.postMessage(Float32Array.from(mono));
    }
    return this.count < 250;
  }
}
registerProcessor("probe-pcm", ProbePCM);
