"""Download the small bilingual CPU voice model with a fixed checksum.

Run from the project directory:
  .venv/Scripts/python.exe deploy/prepare_speaker_model.py
"""
import argparse
import hashlib
from pathlib import Path
import urllib.request


MODEL_NAME = '3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx'
MODEL_URL = f'https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/{MODEL_NAME}'
MODEL_SHA256 = '53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b'
MODEL_SIZE = 28281165


def checksum(path):
    digest = hashlib.sha256()
    with path.open('rb') as model:
        for chunk in iter(lambda: model.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parents[1] / '.models/speaker-recognition' / MODEL_NAME)
    args = parser.parse_args()
    destination = args.output.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_file() and checksum(destination) == MODEL_SHA256:
        print(f'Speaker model ready: {destination}')
        return
    temporary = destination.with_suffix('.onnx.download')
    try:
        request = urllib.request.Request(MODEL_URL, headers={'User-Agent': 'tingxu-model-bootstrap'})
        with urllib.request.urlopen(request, timeout=60) as response, temporary.open('wb') as output:
            total = 0
            while chunk := response.read(1024 * 1024):
                total += len(chunk)
                if total > MODEL_SIZE:
                    raise ValueError('Unexpected speaker model size')
                output.write(chunk)
        if total != MODEL_SIZE or checksum(temporary) != MODEL_SHA256:
            raise ValueError('Speaker model checksum verification failed')
        temporary.replace(destination)
        print(f'Speaker model ready: {destination} ({MODEL_SIZE} bytes)')
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
