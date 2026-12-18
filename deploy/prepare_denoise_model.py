"""Download the offline AI speech-enhancement model (DPDFNet) for the Audio Restore feature.

Run from the project directory:
  .venv/Scripts/python.exe deploy/prepare_denoise_model.py
"""
import argparse
from pathlib import Path
import urllib.request

MODEL_NAME = 'dpdfnet_baseline.onnx'
MODEL_URL = f'https://github.com/k2-fsa/sherpa-onnx/releases/download/speech-enhancement-models/{MODEL_NAME}'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--output',
        type=Path,
        default=Path(__file__).resolve().parents[1] / '.models/speech-enhancement' / MODEL_NAME,
    )
    args = parser.parse_args()
    destination = args.output.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_file() and destination.stat().st_size > 1_000_000:
        print(f'Speech enhancement model ready: {destination} ({destination.stat().st_size} bytes)')
        return
    temporary = destination.with_suffix('.onnx.download')
    try:
        request = urllib.request.Request(MODEL_URL, headers={'User-Agent': 'tingxu-model-bootstrap'})
        with urllib.request.urlopen(request, timeout=90) as response, temporary.open('wb') as output:
            while chunk := response.read(1024 * 1024):
                output.write(chunk)
        temporary.replace(destination)
        print(f'Speech enhancement model ready: {destination} ({destination.stat().st_size} bytes)')
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
