class PCMProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.samples = [];
    this.cursor = 0;
    this.step = sampleRate / 16000;
  }

  process(inputs) {
    const input = inputs[0]?.[0];
    if (!input) return true;
    for (let i = 0; i < input.length; i++) this.samples.push(input[i]);
    const pcm = [];
    while (this.cursor + 1 < this.samples.length) {
      const index = Math.floor(this.cursor);
      const fraction = this.cursor - index;
      const value = this.samples[index] * (1 - fraction) + this.samples[index + 1] * fraction;
      pcm.push(Math.round(Math.max(-1, Math.min(1, value)) * 32767));
      this.cursor += this.step;
    }
    const consumed = Math.floor(this.cursor);
    if (consumed) {
      this.samples.splice(0, consumed);
      this.cursor -= consumed;
    }
    if (pcm.length) {
      const buffer = Int16Array.from(pcm).buffer;
      this.port.postMessage(buffer, [buffer]);
    }
    return true;
  }
}
registerProcessor('pcm-processor', PCMProcessor);
