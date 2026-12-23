"""Download two detectors and turn them into the small 8-bit files the app runs. Needed once, on one computer.

Smaug needs a newer transformers than the app's other models, so use a separate environment:

    python -m venv .venv-convert
    .venv-convert\\Scripts\\python.exe -m pip install -r tools/requirements-convert.txt
    .venv-convert\\Scripts\\python.exe tools/convert_models.py

About 8 GB of free disk and 6 GB of free memory are needed. The result is .models/plugin/converted: two files of about
300 to 350 MB each. Copy that folder to the other computers instead of converting again.
"""
import argparse
import sys
import tempfile
from pathlib import Path

import numpy as np
import onnx
import onnxruntime as ort
import torch
from huggingface_hub import snapshot_download
from onnxruntime.quantization import QuantType, quantize_dynamic
from onnxruntime.quantization.matmul_nbits_quantizer import MatMulNBitsQuantizer
from PIL import Image
from safetensors.torch import load_file

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sentinel_ai.config import DEFAULT_MODEL_REGISTRY, MODEL_CACHE  # noqa: E402

OUT = MODEL_CACHE / "converted"
PATCHES = 33 * 33                 # one 528 px crop in 16 px patches


def fetch(plugin_id):
    spec = DEFAULT_MODEL_REGISTRY[plugin_id]
    return Path(snapshot_download(spec.hf_model_id, revision=spec.revision, cache_dir=MODEL_CACHE.parent / "sources",
                                  allow_patterns=["*.json", "*.safetensors", "*.jinja"]))


def smaug(folder: Path):
    from transformers import AutoModel, AutoProcessor
    source = fetch("smaug_origin")
    model = AutoModel.from_pretrained(source, dtype=torch.float32, local_files_only=True, use_kernels=False).eval()
    dense = load_file(source / "3_Dense" / "model.safetensors")
    weight = next(v for k, v in dense.items() if "weight" in k).float()
    bias = next(v for k, v in dense.items() if "bias" in k).float()
    processor = AutoProcessor.from_pretrained(source, local_files_only=True)
    processor.image_processor.max_soft_tokens = processor.image_processor.image_seq_length = 140
    crop = Image.radial_gradient("L").resize((528, 528)).convert("RGB")
    x = processor(images=[[crop]], text=[getattr(processor, "image_token", "<|image|>")], return_tensors="pt")

    class Smaug(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.model = model
            for name, value in (("ids", x["input_ids"]), ("mask", x["attention_mask"]),
                                ("positions", x["image_position_ids"][:, :PATCHES]), ("w", weight), ("b", bias)):
                self.register_buffer(name, value)

        def forward(self, pixel_values):
            hidden = self.model(input_ids=self.ids, attention_mask=self.mask, pixel_values=pixel_values,
                                image_position_ids=self.positions).last_hidden_state
            return torch.nn.functional.normalize(hidden.mean(1), dim=1) @ self.w.T + self.b

    pixels = x["pixel_values"][:, :PATCHES]
    raw, small = folder / "smaug.onnx", folder / "smaug_small.onnx"
    torch.onnx.export(Smaug().eval(), (pixels,), str(raw), input_names=["pixel_values"], output_names=["logit"],
                      dynamo=True, external_data=True)
    del model
    # The export keeps an unused 0.5 GB word table. ONNX Runtime's basic clean-up drops it.
    options = ort.SessionOptions()
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
    options.optimized_model_filepath = str(small)
    options.add_session_config_entry("session.optimized_model_external_initializers_file_name", "smaug_small.data")
    ort.InferenceSession(str(raw), options)
    return small, pixels.numpy()


def gend(folder: Path):
    from transformers import CLIPVisionConfig, CLIPVisionModel
    weights = load_file(fetch("gend_face") / "model.safetensors")
    vision = CLIPVisionModel(CLIPVisionConfig(hidden_size=1024, intermediate_size=4096, num_hidden_layers=24,
                                              num_attention_heads=16, patch_size=14, image_size=224, projection_dim=768))
    prefix = "feature_extractor.vision_model."
    core = getattr(vision, "vision_model", vision)
    missing, unexpected = core.load_state_dict({k[len(prefix):]: v.float() for k, v in weights.items() if k.startswith(prefix)},
                                               strict=False)
    if unexpected or any("position_ids" not in k for k in missing):
        raise SystemExit(f"GenD weights do not fit: missing {missing}, unexpected {unexpected}")

    class GenD(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.vision, self.linear = core, torch.nn.Linear(1024, 2)
            self.linear.load_state_dict({"weight": weights["model.linear.weight"].float(), "bias": weights["model.linear.bias"].float()})

        def forward(self, pixel_values):
            return self.linear(torch.nn.functional.normalize(self.vision(pixel_values).pooler_output, dim=1))

    pixels = torch.randn(1, 3, 224, 224, generator=torch.Generator().manual_seed(0))
    raw = folder / "gend.onnx"
    torch.onnx.export(GenD().eval(), (pixels,), str(raw), input_names=["pixel_values"], output_names=["logits"],
                      dynamic_axes={"pixel_values": {0: "n"}, "logits": {0: "n"}}, opset_version=17, dynamo=False)
    return raw, pixels.numpy()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("models", nargs="*", choices=["smaug", "gend", []], help="default: both")
    OUT.mkdir(parents=True, exist_ok=True)
    for name in parser.parse_args().models or ["gend", "smaug"]:
        with tempfile.TemporaryDirectory(prefix="convert-", ignore_cleanup_errors=True) as folder:
            source, pixels = {"smaug": smaug, "gend": gend}[name](Path(folder))
            if name == "smaug":
                target = OUT / "smaug_int8.onnx"
                quantize_dynamic(str(source), str(target), op_types_to_quantize=["MatMul", "Gemm"], per_channel=True,
                                 reduce_range=True, weight_type=QuantType.QInt8, extra_options={"DefaultTensorType": 1})
            else:
                # Fully 8-bit GenD gave real faces higher values. Shrinking only the weights stays close to the original.
                target = OUT / "gend_w8.onnx"
                small = MatMulNBitsQuantizer(onnx.load(str(source)), bits=8, block_size=32, is_symmetric=True, accuracy_level=4)
                small.process()
                small.model.save_model_to_file(str(target), False)
            value = ort.InferenceSession(str(target)).run(None, {"pixel_values": pixels})[0]
            print(f"{target}  {target.stat().st_size / 1e6:.0f} MB  test output {np.round(value, 3).tolist()}", flush=True)


if __name__ == "__main__":
    main()
