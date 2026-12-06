"""Pytest setup: lets tests import src/ and config/ from the repo root.

RapidOCR is only needed to OCR real images. If it is not installed (for
example in a lightweight test environment), a stub keeps imports working.
"""
import sys
import types

try:
    import rapidocr_onnxruntime  # noqa: F401
except ImportError:  # pragma: no cover
    stub = types.ModuleType("rapidocr_onnxruntime")
    stub.RapidOCR = object
    sys.modules["rapidocr_onnxruntime"] = stub
