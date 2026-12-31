"""本地 TTS 封装：sherpa-onnx OfflineTts（vits-melo-tts-zh_en），替换 edge-tts 外网依赖。
模型 CPU 实时，不占显存；与 ASR 同栈（sherpa-onnx）。"""
import os

import sherpa_onnx

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.path.join(HERE, 'models')
MODEL_SUBDIR = 'vits-melo-tts-zh_en'
SAMPLE_RATE = 44100
NUM_THREADS = 4


class LocalTts:
    def __init__(self):
        m = os.path.join(MODEL_DIR, MODEL_SUBDIR)
        self.tts = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(
                vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                    model=os.path.join(m, 'model.onnx'),
                    tokens=os.path.join(m, 'tokens.txt'),
                    lexicon=os.path.join(m, 'lexicon.txt'),
                    dict_dir=os.path.join(m, 'dict'),
                ),
                num_threads=NUM_THREADS,
            )))

    def synthesize(self, text, sid=0, speed=1.0):
        """合成一句，返回 (pcm16_bytes, sample_rate)。text 为空返回 None。
        峰值归一化到 0.95：melo 原始输出偏轻（peak~0.15），不归一响度低于 edge-tts 基线。"""
        text = text.strip()
        if not text:
            return None
        a = self.tts.generate(text, sid=sid, speed=speed)
        import array
        peak = max((abs(s) for s in a.samples), default=0.0)
        gain = 0.95 / peak if peak > 1e-6 else 1.0
        buf = array.array('h', (max(-32768, min(32767, int(round(s * gain * 32767)))) for s in a.samples))
        return buf.tobytes(), a.sample_rate