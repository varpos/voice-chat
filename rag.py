"""RAG 向量知识库：分块 → bge-small-zh-v1.5 onnx 嵌入（CLS+L2）→ numpy 向量库 → 余弦 top-k。
免 torch（onnxruntime+tokenizers）。bge 约定：query 加指令前缀，passage 不加。
CLI: python rag.py build ｜ python rag.py search <query>"""
import glob
import json
import os
import re
import sys
import time

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.environ.get('RAG_MODEL_DIR', os.path.join(HERE, 'models', 'bge-small-zh-v1.5'))
ONNX = os.path.join(MODEL_DIR, 'model_quantized.onnx')
TOK_JSON = os.path.join(MODEL_DIR, 'tokenizer.json')
STORE_DIR = os.environ.get('RAG_STORE_DIR', os.path.join(HERE, 'rag_store'))
VECTORS = os.path.join(STORE_DIR, 'vectors.npy')
CHUNKS = os.path.join(STORE_DIR, 'chunks.json')

QUERY_INSTRUCTION = '为这个句子生成表示以用于检索相关文章：'  # bge：仅 query 加，passage 不加
CHUNK_SIZE = int(os.environ.get('RAG_CHUNK_SIZE', '300'))
MAX_SEQ = 512
BATCH = 32
ALLOW_EXT = {'.md', '.py', '.txt'}
EXCLUDE_DIRS = {'.venv', 'venv', '__pycache__', '.git', 'node_modules', 'models', 'rag_store',
                'eval', 'samples', '.pi', 'site-packages', 'dist-packages', '.tox'}  # 笔记目录内嵌技能 venv 库文件须排除

# 句/行边界：中英句末标点 + 换行（代码按行、文档按句切）
_SENT = re.compile(r'(?<=[。！？；;!?])|(?<=\n)')


def _resolve_sources():
    """RAG_SOURCES：逗号分隔。目录=收集 ALLOW_EXT；glob=展开；文件=直接用。RAG_NOTES_DIR 个人笔记（确认后填）。"""
    raw = os.environ.get('RAG_SOURCES', 'docs,*.py')
    notes = os.environ.get('RAG_NOTES_DIR', '')
    files = []

    def add_dir(d):
        for root, dirs, fs in os.walk(d):
            dirs[:] = [x for x in dirs if x not in EXCLUDE_DIRS]
            for fn in fs:
                if os.path.splitext(fn)[1].lower() in ALLOW_EXT:
                    files.append(os.path.join(root, fn))

    def add_spec(s):
        p = s if os.path.isabs(s) else os.path.join(HERE, s)
        if os.path.isdir(p):
            add_dir(p)
        elif os.path.isfile(p):
            files.append(p)
        else:
            for g in glob.glob(p, recursive=True):
                if os.path.isfile(g):
                    files.append(g)
                elif os.path.isdir(g):
                    add_dir(g)

    for s in raw.split(','):
        if s.strip():
            add_spec(s.strip())
    if notes and os.path.isdir(notes):
        add_dir(notes)
    seen, out = set(), []
    for f in files:
        rf = os.path.normpath(f)
        if rf not in seen:
            seen.add(rf)
            out.append(f)
    return out


def chunk_text(text):
    """按句/行切、贪心打包到 ~CHUNK_SIZE，块间以上一单元重叠保持上下文连续。"""
    text = re.sub(r'\r\n?', '\n', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    sents = [s for s in _SENT.split(text) if s.strip()]
    chunks, cur, last = [], '', ''
    for s in sents:
        if cur and len(cur) + len(s) > CHUNK_SIZE:
            chunks.append(cur.strip())
            cur = (last + s) if last else s
        else:
            cur = cur + s if cur else s
        last = s
    if cur.strip():
        chunks.append(cur.strip())
    return [c for c in chunks if c]


class Embedder:
    _inst = None

    def __init__(self):
        so = ort.SessionOptions()
        so.log_severity_level = 3
        so.inter_op_num_threads = 1
        self.sess = ort.InferenceSession(ONNX, so, providers=['CPUExecutionProvider'])
        self.tok = Tokenizer.from_file(TOK_JSON).compile()
        self._has_ttype = any(i.name == 'token_type_ids' for i in self.sess.get_inputs())

    @classmethod
    def get(cls):
        if cls._inst is None:
            cls._inst = cls()
        return cls._inst

    def encode_batch(self, texts):
        n = len(texts)
        raw = []
        for t in texts:
            e = self.tok.encode(t)
            ids, mask = list(e.ids), list(e.attention_mask)
            if len(ids) > MAX_SEQ:  # 手动截断，保 [CLS]/[SEP]
                ids = [ids[0]] + ids[1:MAX_SEQ - 1] + [ids[-1]]
                mask = [1] * MAX_SEQ
            raw.append((ids, mask))
        maxlen = max(len(ids) for ids, _ in raw)
        ids = np.zeros((n, maxlen), dtype=np.int64)
        mask = np.zeros((n, maxlen), dtype=np.int64)
        for i, (ids_i, mask_i) in enumerate(raw):
            ids[i, :len(ids_i)] = ids_i
            mask[i, :len(mask_i)] = mask_i
        feed = {'input_ids': ids, 'attention_mask': mask}
        if self._has_ttype:
            feed['token_type_ids'] = np.zeros((n, maxlen), dtype=np.int64)
        outs = self.sess.run(None, feed)
        lhs = next((o for o in outs if o.ndim == 3), None)
        emb = lhs[:, 0, :] if lhs is not None else outs[0]  # CLS 池化
        nrm = np.linalg.norm(emb, axis=1, keepdims=True)
        return emb / np.where(nrm > 0, nrm, 1.0)  # L2 归一化 → 余弦=点积

    def encode(self, text):
        return self.encode_batch([text])[0]


def build_index(progress=None):
    """扫描源→分块→嵌入→文件级原子写 store。返回块数。"""
    texts, sources = [], []
    for f in _resolve_sources():
        try:
            content = open(f, encoding='utf-8', errors='replace').read()
        except OSError:
            continue
        try:
            rel = os.path.relpath(f, HERE).replace(os.sep, '/')
        except ValueError:  # 跨盘源（如 E: 笔记 vs D: 项目）：用绝对路径作来源标注
            rel = f.replace(os.sep, '/')
        for c in chunk_text(content):
            texts.append(c)
            sources.append(rel)
    if not texts:
        return 0
    emb = Embedder.get()
    vecs = np.vstack([emb.encode_batch(texts[i:i + BATCH])
                      for i in range(0, len(texts), BATCH)]).astype(np.float32)
    if progress:
        progress(len(texts), len(texts))
    os.makedirs(STORE_DIR, exist_ok=True)
    tmp_v = os.path.join(STORE_DIR, 'vectors.tmp.npy')  # np.save 自动补 .npy，临时名须以 .npy 结尾
    np.save(tmp_v, vecs)
    os.replace(tmp_v, VECTORS)
    tmp_c = CHUNKS + '.tmp'
    with open(tmp_c, 'w', encoding='utf-8') as fh:
        json.dump([{'text': t, 'source': s} for t, s in zip(texts, sources)],
                  fh, ensure_ascii=False)
    os.replace(tmp_c, CHUNKS)
    return len(texts)


def retrieve(query, top_k=4, min_score=0.0):
    """query（自动加 bge 指令）→ top-k 块 [{'text','source','score'}]。store 缺失/损坏返回 []。"""
    if not (os.path.exists(VECTORS) and os.path.exists(CHUNKS)):
        return []
    try:
        vecs = np.load(VECTORS)
        chunks = json.load(open(CHUNKS, encoding='utf-8'))
    except (OSError, ValueError):
        return []
    if len(chunks) != len(vecs):
        return []
    q = Embedder.get().encode(QUERY_INSTRUCTION + query)
    sims = vecs @ q
    out = []
    for i in np.argsort(-sims)[:top_k]:
        if sims[i] < min_score:
            break
        c = chunks[int(i)]
        out.append({'text': c['text'], 'source': c['source'], 'score': round(float(sims[i]), 4)})
    return out


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'build'
    if cmd == 'build':
        t0 = time.time()
        n = build_index()
        print(f'built {n} chunks in {time.time() - t0:.1f}s', flush=True)
    elif cmd == 'search':
        q = ' '.join(sys.argv[2:])
        print(f'query: {q}', flush=True)
        for r in retrieve(q, top_k=5):
            print(f"[{r['score']}] {r['source']}: {r['text'][:70]}", flush=True)
    else:
        print('usage: python rag.py build | search <query>', flush=True)