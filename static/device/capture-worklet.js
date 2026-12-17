/* Roda na thread de áudio. Faz o que o microfone I2S do aparelho entregaria:
 * mono, 16 kHz, em quadros de 512 amostras (32 ms).
 * O navegador captura a 44,1/48 kHz; aqui reduzimos para 16 kHz tirando a média
 * de cada janela (um filtro passa-baixa simples, bom o bastante para voz). */
class KoraCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;
    this.pos = 0;          // posição fracionária dentro da janela atual
    this.acc = 0;
    this.count = 0;
    this.frame = new Float32Array(512);
    this.n = 0;
  }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    for (let i = 0; i < ch.length; i++) {
      this.acc += ch[i];
      this.count++;
      this.pos += 1;
      if (this.pos >= this.ratio) {
        this.pos -= this.ratio;
        this.frame[this.n++] = this.acc / this.count;
        this.acc = 0;
        this.count = 0;
        if (this.n === 512) {
          this.port.postMessage(this.frame, [this.frame.buffer]);
          this.frame = new Float32Array(512);
          this.n = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor("kora-capture", KoraCapture);
