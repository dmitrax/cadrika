"""The models: named by the commit they were published in, checked by their sums.

GigaAM v4 e2e and Silero VAD, both under MIT, in the ONNX form of istupakov. Full precision
only: a quantized export was seen to give text on one processor and nonsense on another.
YuNet finds faces: MIT too, from the collection of OpenCV.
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


FACES = (
    File(
        ".",
        "https://media.githubusercontent.com/media/opencv/opencv_zoo/"
        "48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_detection_yunet/"
        "face_detection_yunet_2023mar.onnx",
        232_589,
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    ),
)


def _folder() -> Path:
    return paths.data_dir() / "speech" / NAME


def _faces() -> Path:
    return paths.data_dir() / "faces" / "yunet-2023mar"


def find() -> Path:
    """The folder with `asr` and `vad`. It is put in place whole, so being there is enough."""
    if not _folder().is_dir():
        raise CadrikaError("model_missing", "the speech model is not here", hint="speech.install")
    return _folder()


def find_faces() -> Path:
    if not _faces().is_dir():
        raise CadrikaError("model_missing", "the model of faces is not here", hint="faces.install")
    return _faces() / FACES[0].url.rpartition("/")[2]


def install(source: Path | None = None) -> Path:
    return _install(_folder(), FILES, "speech.install", source)


def install_faces(source: Path | None = None) -> Path:
    return _install(_faces(), FACES, "faces.install", source)


def _install(target: Path, files: tuple[File, ...], tool: str, source: Path | None) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".new-", dir=target.parent) as temporary:
        ready = Path(temporary) / "ready"
        for file in files:
            place = ready / file.folder / file.url.rpartition("/")[2]
            place.parent.mkdir(parents=True, exist_ok=True)
            if source is not None:
                shutil.copyfile(download.find_copy(source, file.url, file.size, file.sha256), place)
            else:
                hint = f"install from a folder with the files: {tool} --source DIR"
                download.fetch(file.url, place, CLIENT, hint)
            download.require_sum(place, file.url, file.sha256)
        if target.exists():
            os.replace(target, Path(temporary) / "old")
        os.replace(ready, target)
    return target
