// マイク入力を AmiVoice 用の 16kHz / 16bit / mono リトルエンディアン PCM(Int16) へ
// ダウンサンプリングする AudioWorklet（設計書 §9）。
// process() に渡る Float32（AudioContext の sampleRate）を蓄積し、16kHz へ間引いて
// Int16 に変換、ArrayBuffer をメインスレッドへ転送する。メインスレッドが /ws/asr へ
// バイナリフレームとして送る。
//
// 注: Int16Array のバイト列は実行環境のエンディアンに従う。主要ブラウザ環境は
// リトルエンディアンであり、AmiVoice の LSB16K と一致する。
class DownsamplerProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._targetRate = 16000;
    // sampleRate は AudioWorkletGlobalScope のグローバル（入力のサンプリングレート）。
    this._ratio = sampleRate / this._targetRate;
    this._carry = []; // 未消費の入力サンプル（Float32）
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || input.length === 0) {
      return true;
    }
    const channel = input[0]; // mono（最初のチャンネルのみ使用）
    if (!channel || channel.length === 0) {
      return true;
    }

    for (let i = 0; i < channel.length; i++) {
      this._carry.push(channel[i]);
    }

    const outCount = Math.floor(this._carry.length / this._ratio);
    if (outCount <= 0) {
      return true;
    }

    const out = new Int16Array(outCount);
    for (let i = 0; i < outCount; i++) {
      const sample = this._carry[Math.floor(i * this._ratio)];
      const clamped = Math.max(-1, Math.min(1, sample));
      out[i] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
    }

    // 消費済みサンプルを破棄し、端数を次回へ持ち越す。
    const consumed = Math.floor(outCount * this._ratio);
    this._carry = this._carry.slice(consumed);

    this.port.postMessage(out.buffer, [out.buffer]);
    return true;
  }
}

registerProcessor("downsampler", DownsamplerProcessor);
