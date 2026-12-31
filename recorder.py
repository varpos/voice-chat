"""真人录音：逐句朗读进麦克风，生成 eval/human/NN.wav（16k 单声道）。
在你自己的终端跑（需看到句子）：.venv/Scripts/python recorder.py [--seconds 8] [--only 3,7]
每句：显示句子→ffmpeg 先起预热 2 秒→▶提示后窗口内朗读。录错用 --only 重录该句。"""
import argparse
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'eval', 'human')
FFMPEG = r'E:/app/ffmpeg-9.0.2-full_build/bin/ffmpeg.exe'
DEFAULT_MIC = '麦克风 (USBAudio1.0)'

sys.path.insert(0, HERE)
from eval import SENTENCES  # 与评估同句源，CER 直接可比


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--seconds', type=float, default=8.0, help='每句录音窗口秒数')
    ap.add_argument('--only', default='', help='只重录指定句号，如 3,7,12')
    ap.add_argument('--mic', default=DEFAULT_MIC, help='dshow 音频设备名')
    args = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    todo = ([int(x) for x in args.only.split(',')] if args.only
            else list(range(1, len(SENTENCES) + 1)))
    for i in todo:
        sent = SENTENCES[i - 1]
        dest = os.path.join(OUT, f'{i:02d}.wav')
        print(f'\n[{i:02d}/{len(SENTENCES)}] {sent}', flush=True)
        # ffmpeg 先起：dshow 设备打开有 1.5-2s 延迟，准备期后才起进程会把
        # 句首几个字吞在采集开始前（实测教训：20 句中 11 句首截断）
        proc = subprocess.Popen(
            [FFMPEG, '-y', '-f', 'dshow', '-i', f'audio={args.mic}',
             '-t', str(args.seconds + 2), '-ac', '1', '-ar', '16000', dest],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        time.sleep(2)  # 设备预热，采集已就绪
        print('  ▶ 现在朗读（窗口内）...', flush=True)
        _, err = proc.communicate()
        if proc.returncode != 0:
            print(f'  录音失败: {err.decode("utf-8", "replace")[-300:]}', flush=True)
            print('  提示：麦克风若被浏览器语音页占用，关掉该标签后 --only 重录本句', flush=True)
            sys.exit(1)
        print(f'  已存 {dest}（{os.path.getsize(dest) // 1024}KB）', flush=True)
    print('RECORD_DONE', flush=True)


if __name__ == '__main__':
    main()
