"""Download pinned model data only during explicit setup."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlretrieve

ROOT = Path(__file__).resolve().parent / 'data' / 'minilm-v1'
URL = 'https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/resolve/e8f8c211226b894fcb81acc59f3b34ba3efd5f42/'
FILES = {
    'tokenizer.json': '2c3387be76557bd40970cec13153b3bbf80407865484b209e655e5e4729076b8',
    'onnx/model_quint8_avx2.onnx': '98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f',
}

if __name__ == '__main__':
    ROOT.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=ROOT) as temp:
        for name, digest in FILES.items():
            dest = ROOT / Path(name).name
            if dest.exists() and sha256(dest.read_bytes()).hexdigest() == digest:
                continue
            print('Downloading', name, flush=True)
            file = Path(temp) / dest.name
            urlretrieve(URL + name, file)
            if sha256(file.read_bytes()).hexdigest() != digest:
                raise ValueError('Checksum mismatch: ' + name)
            file.replace(dest)
    print('MiniLM ready')
