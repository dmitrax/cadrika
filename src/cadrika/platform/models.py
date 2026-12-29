"""The speech models: named by the commit they were published in, checked by their sums.

GigaAM v4 e2e and Silero VAD, both under MIT, in the ONNX form of istupakov. Full precision
only: a quantized export was seen to give text on one processor and nonsense on another.
"""

import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from cadrika.core.errors import CadrikaError
from cadrika.platform import download, paths

NAME = "gigaam-v4-e2e"
CLIENT = "model-installer/1.0"
HUB = "https://huggingface.co/istupakov"
GIGAAM = f"{HUB}/gigaam-v4-onnx/resolve/ca06ac6f19de8e321a12e6a7804fc0975a04d293"
SILERO = f"{HUB}/silero-vad-onnx/resolve/4eb445749f1adca3812a6a971e870c7d344d733d"


@dataclass(frozen=True)
class File:
    folder: str
    url: str
    size: int
    sha256: str


FILES = (
    File(
        "asr",
        f"{GIGAAM}/v4_rnnt_encoder.onnx",
        943_176_567,
        "401ab97114efab14de7e88a94a86e13e70867a38b065d1a1dd059e62bf94f26e",
    ),
    File(
        "asr",
        f"{GIGAAM}/v4_rnnt_e2e_decoder.onnx",
        4_620_615,
        "0dff58fd3ae31fb45eee39c31c4b1ceccba22af23ae86cd6363bf87596e6f0e3",
    ),
    File(
        "asr",
        f"{GIGAAM}/v4_rnnt_e2e_joint.onnx",
        2_724_327,
        "290ab323122f1c2381168000dc89d8fd172734f1480cf6ad8887353b865bfe4c",
    ),
    File(
        "asr",
        f"{GIGAAM}/v4_rnnt_e2e_vocab.txt",
        9_982,
        "4af4f59269ff664ea6a55838b12fa0cb5e07bd5e019202b4d38b3fbc9275e923",
    ),
    File(
        "asr",
        f"{GIGAAM}/config.json",
        259,
        "90a6eaf3b2c8de5b64cd42cebd7b7816a0cec6d75cc175b6647b84b1a0649b7d",
    ),
    File(
        "vad",
        f"{SILERO}/silero_vad.onnx",
        2_204_103,
        "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31",
    ),
    File(
        "vad",
        f"{SILERO}/config.json",
        30,
        "1094039d370c82889582ba739a3d1caac5754c8b3a17a66a534200c9f72086e2",
    ),
)


def _folder() -> Path:
    return paths.data_dir() / "speech" / NAME


def find() -> Path:
    """The folder with `asr` and `vad`. It is put in place whole, so being there is enough."""
    if not _folder().is_dir():
        raise CadrikaError("model_missing", "the speech model is not here", hint="speech.install")
    return _folder()


def install(source: Path | None = None) -> Path:
    target = _folder()
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".new-", dir=target.parent) as temporary:
        ready = Path(temporary) / "ready"
        for file in FILES:
            place = ready / file.folder / file.url.rpartition("/")[2]
            place.parent.mkdir(parents=True, exist_ok=True)
            if source is not None:
                shutil.copyfile(download.find_copy(source, file.url, file.size, file.sha256), place)
            else:
                hint = "install from a folder with the files: speech.install --source DIR"
                download.fetch(file.url, place, CLIENT, hint)
            download.require_sum(place, file.url, file.sha256)
        if target.exists():
            os.replace(target, Path(temporary) / "old")
        os.replace(ready, target)
    return target
