"""流式 ASR 封装：流式 zipformer + 识别器端点检测断句（sherpa-onnx 2.0.4）。
M1 用端点检测分段；M2 barge-in 再引入 VAD 做说话中检测。
并发：识别器（权重/内存）全进程加载一次共享，每连接 new_session() 取独立流（状态隔离）。"""
import os

import sherpa_onnx

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.path.join(HERE, 'models')
MODEL_SUBDIR = 'sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20'
SAMPLE_RATE = 16000
NUM_THREADS = 4


class AsrRecognizer:
    """只加载一次的识别器；create_stream 出的流可被多会话共享解码。"""

    def __init__(self):
        m = os.path.join(MODEL_DIR, MODEL_SUBDIR)
        self.rec = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=os.path.join(m, 'tokens.txt'),
            encoder=os.path.join(m, 'encoder-epoch-99-avg-1.int8.onnx'),
            decoder=os.path.join(m, 'decoder-epoch-99-avg-1.onnx'),
            joiner=os.path.join(m, 'joiner-epoch-99-avg-1.int8.onnx'),
            num_threads=NUM_THREADS,
            decoding_method='greedy_search',
            enable_endpoint_detection=True)  # rule2 试过 0.7 会句中误切（测试音频停顿>0.7s），保持默认

    def new_session(self):
        return AsrSession(self.rec)


class AsrSession:
    """单连接识别会话：独立 stream + 端点状态。"""

    def __init__(self, rec):
        self.rec = rec
        self.stream = rec.create_stream()

    def feed(self, samples_f32):
        """喂 16k float32 采样；端点触发时返回整句文本，否则 None。"""
        self.stream.accept_waveform(SAMPLE_RATE, samples_f32)
        while self.rec.is_ready(self.stream):
            self.rec.decode_stream(self.stream)
        if self.rec.is_endpoint(self.stream):
            t = self.rec.get_result_all(self.stream).text.strip()
            self.rec.reset(self.stream)
            return t or None
        return None


class AsrPipeline(AsrRecognizer):
    """兼容旧 API（verify_tts/test_asr/eval 等单进程调用方）：识别器＋单会话，feed 直达该会话。"""

    def __init__(self):
        super().__init__()
        self._session = self.new_session()

    @property
    def stream(self):
        return self._session.stream

    def feed(self, samples_f32):
        return self._session.feed(samples_f32)


class VadGate:
    """silero VAD：只判「用户是否在说话」（barge-in 触发器），断句仍由识别器端点检测负责。"""

    def __init__(self, threshold=0.5):
        self.model = sherpa_onnx.VadModel.create(sherpa_onnx.VadModelConfig(
            silero_vad=sherpa_onnx.SileroVadModelConfig(
                model=os.path.join(MODEL_DIR, 'silero_vad.onnx'),
                threshold=threshold,
                min_speech_duration=0.25,
                min_silence_duration=0.5)))
        self._window = self.model.window_size()
        self._buf = []

    def is_speech(self, samples_f32):
        """VadModel.is_speech 要求每次恰好 window_size(512) 采样，这里做缓冲切分。"""
        self._buf.extend(samples_f32)
        speech = False
        w = self._window
        while len(self._buf) >= w:
            speech = self.model.is_speech(self._buf[:w]) or speech
            self._buf = self._buf[w:]
        return speech