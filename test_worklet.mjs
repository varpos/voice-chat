// AudioWorklet 迁移自检：从 index.html 提取 WORKLET_SRC，stub 驱动 process()。
// 验证：①内联脚本整体语法 ②32×128 帧成 4096 块 ③float→Int16 截断/钳位与旧 ScriptProcessor 实现一致
// ④静音输出清零 ⑤空输入安全 ⑥buffer 所有权 transfer
import { readFileSync } from 'node:fs';

const html = readFileSync(new URL('./index.html', import.meta.url), 'utf8');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
new Function(script);  // 语法检查（不执行浏览器 API）

const m = script.match(/const WORKLET_SRC = `([\s\S]*?)`;/);
if (!m) throw new Error('WORKLET_SRC not found');
let Captured = null;
new Function('AudioWorkletProcessor', 'registerProcessor', m[1])(
  class AudioWorkletProcessor {}, (name, cls) => { Captured = cls; });

const make = sink => { const w = new Captured(); w.port = { postMessage: sink }; return w; };
const msgs = [];
const wk = make((buf, transfer) => msgs.push({ buf, transfer }));
const feed = (w, blocks, v) => {
  for (let b = 0; b < blocks; b++) {
    const f = new Float32Array(128);
    for (let i = 0; i < 128; i++) f[i] = v(b * 128 + i);
    const out = [[new Float32Array(128).fill(1)]];
    if (w.process([{ 0: f }], out) !== true) throw new Error('process should return true');
    if (out[0][0][0] !== 0) throw new Error('output should be zeroed');
  }
};

feed(wk, 32, i => Math.sin(i / 50));
if (msgs.length !== 1) throw new Error(`expected 1 block, got ${msgs.length}`);
const { buf, transfer } = msgs[0];
if (!Array.isArray(transfer) || transfer[0] !== buf) throw new Error('should transfer buffer ownership');
const i16 = new Int16Array(buf);
if (i16.length !== 4096) throw new Error('block should be 4096 samples');
const exp = i => Math.trunc(Math.max(-32768, Math.min(32767, Math.sin(i / 50) * 32767)));
for (let j = 0; j < 4096; j += 997) if (i16[j] !== exp(j)) throw new Error(`sample ${j}: ${i16[j]} != ${exp(j)}`);

feed(wk, 1, () => 0.5);  // 发块后余 128 帧不满块，不应发
if (msgs.length !== 1) throw new Error('incomplete block should not emit');

const clamp = [];
feed(make(b => clamp.push(b)), 32, () => 2.0);  // 超幅钳位
if (new Int16Array(clamp[0])[0] !== 32767) throw new Error('clamp failed');

const wk3 = make(() => { throw new Error('empty input must not emit'); });
if (wk3.process([], [[new Float32Array(128)]]) !== true) throw new Error('empty input should return true');

console.log('WORKLET_OK');
