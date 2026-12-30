"""Pluggable Office Security Object / Laptop Monitoring Analyzer.

Architecture & honesty guarantees:
- WICPS bundles MegaDetector v5a + Google SpeciesNet v4.0.3a, neither of which
  detects laptops or indoor office assets.
- This module defines a clean ``OfficeObjectDetector`` protocol so a compatible
  COCO/YOLO/TorchVision object detector plugin can be registered when weights are
  provisioned locally.
- The built-in ``BaselineDiffWorkstationAnalyzer`` is a real CPU-based baseline
  comparison analyzer (mean brightness, edge-variance blur score, normalized L1
  patch similarity against a stored workstation baseline thumbnail). It ALWAYS
  reports ``backend="baseline_diff_heuristic"`` and ``class_verified=False`` so
  heuristic visual change is never misreported as verified laptop removal.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
import math
from typing import Any, Protocol


@dataclass(frozen=True)
class ObjectDetectionSample:
    backend: str
    class_verified: bool
    detected_count: int | None
    similarity_to_baseline: float | None
    frame_brightness: float | None
    frame_blur_score: float | None
    notes: str


class OfficeObjectDetector(Protocol):
    backend_name: str
    class_verified: bool

    def analyze_zone_crop(
        self,
        current_jpeg: bytes,
        *,
        baseline_features: dict[str, Any] | None,
        object_type: str = "laptop",
    ) -> ObjectDetectionSample: ...


def compute_grid_similarity(vec_a: list[float], vec_b: list[float]) -> float | None:
    """Pure-Python normalized L1 similarity in [0.0, 1.0] between two luminance grids."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return None
    diff_sum = sum(abs(float(a) - float(b)) for a, b in zip(vec_a, vec_b))
    max_diff = 255.0 * len(vec_a)
    if max_diff <= 0:
        return None
    sim = 1.0 - (diff_sum / max_diff)
    return round(max(0.0, min(1.0, sim)), 4)


def compute_blur_and_brightness_from_grid(
    grid: list[float],
    width: int,
    height: int,
) -> tuple[float, float]:
    """Pure-Python brightness mean & finite-difference gradient variance sharpness score."""
    if not grid or width <= 1 or height <= 1 or len(grid) != width * height:
        return (0.0, 0.0)
    mean_b = sum(grid) / len(grid)
    grads: list[float] = []
    for y in range(height - 1):
        row_off = y * width
        for x in range(width - 1):
            idx = row_off + x
            gx = abs(grid[idx + 1] - grid[idx])
            gy = abs(grid[idx + width] - grid[idx])
            grads.append(gx + gy)
    if not grads:
        return (round(mean_b, 2), 0.0)
    g_mean = sum(grads) / len(grads)
    var = sum((g - g_mean) ** 2 for g in grads) / len(grads)
    return (round(mean_b, 2), round(math.sqrt(var) * 6.0, 2))


def _decode_luminance_grid(
    jpeg_bytes: bytes,
    *,
    grid_w: int = 32,
    grid_h: int = 24,
) -> tuple[list[float], float, float, str] | None:
    """Decode JPEG bytes into a compact grayscale luminance grid using PIL (preferred) or OpenCV."""
    if not jpeg_bytes:
        return None
    checksum = hashlib.sha256(jpeg_bytes).hexdigest()
    try:
        from PIL import Image, ImageFilter, ImageStat

        with Image.open(io.BytesIO(jpeg_bytes)) as img:
            gray = img.convert("L")
            stat = ImageStat.Stat(gray)
            brightness = float(stat.mean[0]) if stat.mean else 0.0
            edge_stat = ImageStat.Stat(gray.filter(ImageFilter.FIND_EDGES))
            edge_std = float(edge_stat.stddev[0]) if edge_stat.stddev else 0.0
            blur_score = float(edge_std * edge_std * 0.28)
            small = gray.resize((grid_w, grid_h), Image.Resampling.BILINEAR)
            pixels = [float(p) for p in list(small.getdata())]
            return (pixels, round(brightness, 2), round(blur_score, 2), checksum)
    except Exception:
        pass

    try:
        import cv2
        import numpy as np

        arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
        bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if bgr is None or bgr.size == 0:
            return None
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        brightness = float(np.mean(gray))
        blur_score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        small = cv2.resize(gray, (grid_w, grid_h), interpolation=cv2.INTER_AREA)
        pixels = [float(p) for p in small.flatten().tolist()]
        return (pixels, round(brightness, 2), round(blur_score, 2), checksum)
    except Exception:
        return None


def extract_baseline_features(
    jpeg_bytes: bytes,
    *,
    polygon: list[list[float]] | None = None,
) -> dict[str, Any]:
    """Extract compact baseline descriptor JSON for a workstation zone snapshot."""
    cropped_bytes = crop_jpeg_to_polygon_bbox(jpeg_bytes, polygon) if polygon else jpeg_bytes
    decoded = _decode_luminance_grid(cropped_bytes)
    if decoded is None:
        return {
            "extractor": "unavailable",
            "class_verified": False,
            "grid_w": 0,
            "grid_h": 0,
            "grid": [],
            "brightness": None,
            "blur_score": None,
            "sha256": hashlib.sha256(jpeg_bytes).hexdigest() if jpeg_bytes else None,
        }
    grid, brightness, blur_score, checksum = decoded
    return {
        "extractor": "baseline_diff_heuristic",
        "class_verified": False,
        "grid_w": 32,
        "grid_h": 24,
        "grid": [round(v, 1) for v in grid],
        "brightness": brightness,
        "blur_score": blur_score,
        "sha256": checksum,
    }


def crop_jpeg_to_polygon_bbox(
    jpeg_bytes: bytes,
    polygon: list[list[float]] | None,
) -> bytes:
    """Crop JPEG bytes to the normalized bounding box of ``polygon`` when PIL/OpenCV is available."""
    if not jpeg_bytes or not polygon or len(polygon) < 3:
        return jpeg_bytes
    xs = [max(0.0, min(1.0, float(p[0]))) for p in polygon if len(p) >= 2]
    ys = [max(0.0, min(1.0, float(p[1]))) for p in polygon if len(p) >= 2]
    if not xs or not ys:
        return jpeg_bytes
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    if (x1 - x0) < 0.02 or (y1 - y0) < 0.02:
        return jpeg_bytes

    try:
        from PIL import Image

        with Image.open(io.BytesIO(jpeg_bytes)) as img:
            w, h = img.size
            crop = img.crop((int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)))
            buf = io.BytesIO()
            crop.convert("RGB").save(buf, format="JPEG", quality=85)
            return buf.getvalue()
    except Exception:
        return jpeg_bytes


class BaselineDiffWorkstationAnalyzer:
    """Heuristic CPU baseline-comparison analyzer (honestly marked ``class_verified=False``)."""

    backend_name = "baseline_diff_heuristic"
    class_verified = False

    def analyze_zone_crop(
        self,
        current_jpeg: bytes,
        *,
        baseline_features: dict[str, Any] | None,
        object_type: str = "laptop",
    ) -> ObjectDetectionSample:
        decoded = _decode_luminance_grid(current_jpeg)
        if decoded is None:
            return ObjectDetectionSample(
                backend=self.backend_name,
                class_verified=False,
                detected_count=None,
                similarity_to_baseline=None,
                frame_brightness=None,
                frame_blur_score=None,
                notes="Image decoder unavailable (requires Pillow or OpenCV in backend image).",
            )
        cur_grid, brightness, blur_score, _ = decoded
        base_grid = (baseline_features or {}).get("grid") or []
        sim = compute_grid_similarity(base_grid, cur_grid)
        if sim is None:
            return ObjectDetectionSample(
                backend=self.backend_name,
                class_verified=False,
                detected_count=None,
                similarity_to_baseline=None,
                frame_brightness=brightness,
                frame_blur_score=blur_score,
                notes="No compatible baseline captured yet for this workstation zone.",
            )
        return ObjectDetectionSample(
            backend=self.backend_name,
            class_verified=False,
            detected_count=None,
            similarity_to_baseline=sim,
            frame_brightness=brightness,
            frame_blur_score=blur_score,
            notes=(
                f"Heuristic baseline similarity for '{object_type}'={sim:.3f}. "
                "Install a COCO/YOLO object detector plugin for verified class-level detection."
            ),
        )


_REGISTERED_DETECTORS: dict[str, OfficeObjectDetector] = {
    BaselineDiffWorkstationAnalyzer.backend_name: BaselineDiffWorkstationAnalyzer(),
}


def register_object_detector(detector: OfficeObjectDetector) -> None:
    """Extension seam for plugging in a verified COCO/YOLO/TorchVision object detector."""
    _REGISTERED_DETECTORS[detector.backend_name] = detector


def get_object_detector(backend_name: str | None = None) -> OfficeObjectDetector:
    name = (backend_name or BaselineDiffWorkstationAnalyzer.backend_name).strip()
    return _REGISTERED_DETECTORS.get(name) or _REGISTERED_DETECTORS[
        BaselineDiffWorkstationAnalyzer.backend_name
    ]


def get_object_detector_catalog() -> list[dict[str, Any]]:
    return [
        {
            "backend": det.backend_name,
            "class_verified": bool(det.class_verified),
            "available": True,
            "description": (
                "Heuristic baseline thumbnail & lighting/blur comparison (does NOT classify laptops)."
                if not det.class_verified
                else f"Verified object detector plugin ({det.backend_name})."
            ),
        }
        for det in _REGISTERED_DETECTORS.values()
    ]
