"""Optional: make the edit finder from the official TruFor code and weights.

TruFor is copyright (c) 2023 Image Processing Research Group of University Federico II of Naples ('GRIP-UNINA').
Its licence allows use, copying and changes only for informational and nonprofit purposes, and asks that notices are kept
and the authors are named when results are made public. Read LICENSE.txt in the download first. If your use does not
fit, skip this: the app works without it and says that edits were not checked.

1. Download the code (github.com/grip-unina/TruFor, folder TruFor_train_test or test_docker/src) and the weights
   (https://www.grip.unina.it/download/prog/TruFor/TruFor_weights.zip), and unpack both.
2. In the environment from tools/convert_models.py, also install yacs and timm, then run:

    python tools/convert_trufor.py path/to/src path/to/trufor.pth.tar
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sentinel_ai.config import MODEL_CACHE  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("src", type=Path, help="the official src folder, with trufor.yaml in it")
    parser.add_argument("weights", type=Path, help="trufor.pth.tar")
    args = parser.parse_args()
    sys.path.insert(0, str(args.src.resolve()))
    from config import _C as settings
    from models.cmx.builder_np_conf import myEncoderDecoder
    from yacs.config import CfgNode
    settings.merge_from_file(str(args.src / "trufor.yaml"))
    model = myEncoderDecoder(cfg=settings)
    with torch.serialization.safe_globals([(np._core.multiarray.scalar, "numpy.core.multiarray.scalar"), np.dtype, type(np.dtype("float64")), CfgNode]):
        model.load_state_dict(torch.load(args.weights, map_location="cpu", weights_only=True)["state_dict"])

    class TruFor(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.model = model

        def forward(self, image):
            area, confidence, value, _ = self.model(image)
            return torch.softmax(area, 1)[:, 1], torch.sigmoid(confidence)[:, 0], torch.sigmoid(value)

    target = MODEL_CACHE / "converted" / "trufor.onnx"
    target.parent.mkdir(parents=True, exist_ok=True)
    size = {1: "height", 2: "width"}
    torch.onnx.export(TruFor().eval(), (torch.rand(1, 3, 320, 416),), str(target), input_names=["image"],
                      output_names=["map", "confidence", "score"], opset_version=17, dynamo=False,
                      dynamic_axes={"image": {2: "height", 3: "width"}, "map": size, "confidence": size})
    print(f"Saved {target}. The app uses it from its next start.")


if __name__ == "__main__":
    main()
