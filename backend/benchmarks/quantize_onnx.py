"""
Dynamic int8 quantization of the fine-tuned DistilBERT ONNX model.

    python backend/benchmarks/quantize_onnx.py <model_dir>

Reads <model_dir>/model.onnx, writes <model_dir>/model-int8.onnx (~4x smaller,
faster CPU inference). Evaluate afterwards with eval_onnx.py.
"""
import os
import sys


def main():
    d = sys.argv[1]
    src = os.path.join(d, "model.onnx")
    dst = os.path.join(d, "model-int8.onnx")
    from onnxruntime.quantization import QuantType, quantize_dynamic
    quantize_dynamic(src, dst, weight_type=QuantType.QInt8)
    mb = os.path.getsize(dst) / 1e6
    print(f"wrote {dst} ({mb:.1f} MB, was {os.path.getsize(src) / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
