// Capture mono PCM at the provider's required 16 kHz, independently of device rate.
class PCMProcessor extends AudioWorkletProcessor {
  constructor() {
    super(); this.buffer = []; this.position = 0; this.previous = 0; this.finished = false;
    this.port.onmessage = event => {
      if (event.data === 'flush') {
        // Stop capture atomically: no PCM may follow the flush acknowledgement.
        if (!this.finished) {
          while (this.position < 0) { this.append(this.previous); this.position += sampleRate; }
        }
        this.finished = true;
        if (this.buffer.length) {
          const pcm = new Int16Array(this.buffer);
          this.port.postMessage(pcm.buffer, [pcm.buffer]);
          this.buffer = [];
        }
        this.port.postMessage('flushed');
      }
    };
  }
  append(value) {
    value = Math.max(-1, Math.min(1, value));
    this.buffer.push(value < 0 ? value * 32768 : value * 32767);
    if (this.buffer.length === 1600) {
      const pcm = new Int16Array(this.buffer);
      this.port.postMessage(pcm.buffer, [pcm.buffer]);
      this.buffer = [];
    }
  }
  process(inputs) {
    const channel = inputs[0]?.[0];
    if (this.finished || !channel?.length) return true;
    // Keep one sample of lookahead across render quanta so interpolation
    // at 44.1/48 kHz boundaries uses the correct adjacent samples. Integer
    // phase ticks avoid accumulated rounding producing an extra tail sample.
    while (this.position < (channel.length - 1) * 16000) {
      const index = Math.floor(this.position / 16000);
      const fraction = this.position / 16000 - index;
      const left = index < 0 ? this.previous : channel[index];
      const right = channel[index + 1];
      this.append(left + (right - left) * fraction);
      this.position += sampleRate;
    }
    this.position -= channel.length * 16000;
    this.previous = channel[channel.length - 1];
    return true;
  }
}
registerProcessor('pcm-processor', PCMProcessor);
