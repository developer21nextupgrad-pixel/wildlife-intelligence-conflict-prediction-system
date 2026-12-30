"""CPU-compatible ByteTrack multi-object tracker for wildlife video detection.

Implements ByteTrack's two-stage confidence association with:
- Constant-velocity bounding-box motion prediction (Kalman-style EMA velocity filter).
- Stage 1: High-confidence detections matched to active tracks via IoU + center proximity.
- Stage 2: Low-confidence detections matched to remaining unmatched active tracks (recovers
  temporarily occluded or motion-blurred animals without spawning duplicate track IDs).
- Stage 3: Unmatched high-confidence detections matched against recently lost tracks for
  re-entry continuity before allocating a new stable track ID.
- O(1) hash map lookups for active, lost, and finished tracks.
- Weighted species consensus voting per track so the same tracked animal is counted ONCE
  instead of once per frame.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any

import numpy as np

from app.services.classification_confidence import (
    TrackClassificationObservation,
    TrackConsensusResult,
    aggregate_track_taxonomy,
)
from app.services.taxonomy_service import normalize_species_family_universal


def compute_iou_xywh(box_a: tuple[float, float, float, float], box_b: tuple[float, float, float, float]) -> float:
    """Computes Intersection-over-Union for normalized ``(xmin, ymin, width, height)`` boxes."""
    ax1, ay1, aw, ah = box_a
    bx1, by1, bw, bh = box_b
    ax2, ay2 = ax1 + max(0.0, aw), ay1 + max(0.0, ah)
    bx2, by2 = bx1 + max(0.0, bw), by1 + max(0.0, bh)

    ix1 = max(ax1, bx1)
    iy1 = max(ay1, by1)
    ix2 = min(ax2, bx2)
    iy2 = min(ay2, by2)
    inter_w = max(0.0, ix2 - ix1)
    inter_h = max(0.0, iy2 - iy1)
    inter = inter_w * inter_h
    if inter <= 0.0:
        return 0.0

    area_a = max(0.0, aw) * max(0.0, ah)
    area_b = max(0.0, bw) * max(0.0, bh)
    union = area_a + area_b - inter
    if union <= 1e-12:
        return 0.0
    return float(inter / union)


def _solve_linear_assignment(cost_matrix: np.ndarray) -> list[tuple[int, int]]:
    """Solves minimum-cost linear assignment on a 2D matrix.

    Uses ``scipy.optimize.linear_sum_assignment`` when installed, and falls back to an exact
    pure-Python Jonker-Volgenant / Hungarian O(N^3) implementation so tracking works on any CPU
    environment with zero extra C++ build dependencies.
    """
    if cost_matrix.size == 0:
        return []
    rows, cols = cost_matrix.shape
    try:
        from scipy.optimize import linear_sum_assignment  # type: ignore

        r_idx, c_idx = linear_sum_assignment(cost_matrix)
        return [(int(r), int(c)) for r, c in zip(r_idx, c_idx)]
    except Exception:
        pass

    # Exact Hungarian algorithm (padded to square matrix)
    n = max(rows, cols)
    pad_val = float(np.max(cost_matrix)) + 1e3 if cost_matrix.size else 1.0
    square = np.full((n, n), pad_val, dtype=np.float64)
    square[:rows, :cols] = cost_matrix

    u = np.zeros(n + 1, dtype=np.float64)
    v = np.zeros(n + 1, dtype=np.float64)
    p = np.zeros(n + 1, dtype=np.int64)
    way = np.zeros(n + 1, dtype=np.int64)

    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = np.full(n + 1, math.inf, dtype=np.float64)
        used = np.zeros(n + 1, dtype=bool)
        while True:
            used[j0] = True
            i0 = int(p[j0])
            delta = math.inf
            j1 = 0
            for j in range(1, n + 1):
                if not used[j]:
                    cur = float(square[i0 - 1, j - 1]) - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta:
                        delta = minv[j]
                        j1 = j
            for j in range(0, n + 1):
                if used[j]:
                    u[int(p[j])] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = int(way[j0])
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break

    pairs: list[tuple[int, int]] = []
    for j in range(1, n + 1):
        row = int(p[j]) - 1
        col = j - 1
        if 0 <= row < rows and 0 <= col < cols:
            pairs.append((row, col))
    return pairs


@dataclass
class TrackState:
    """Mutable state for a single tracked wildlife individual across sampled video frames."""

    track_id: int
    category: str
    bbox_xywh: tuple[float, float, float, float]
    first_seen_seconds: float
    last_seen_seconds: float
    first_frame_index: int
    last_frame_index: int
    best_frame_index: int
    best_timestamp_seconds: float
    max_confidence: float
    confidence_sum: float = 0.0
    frame_count: int = 1
    vx: float = 0.0
    vy: float = 0.0
    vw: float = 0.0
    vh: float = 0.0
    species_votes: dict[str, float] = field(default_factory=dict)
    species_meta: dict[str, tuple[str | None, str | None, bool]] = field(default_factory=dict)
    last_needs_review: bool = False
    observations: list[TrackClassificationObservation] = field(default_factory=list)
    detector_conf_sum: float = 0.0
    detector_conf_max: float = 0.0
    cls_conf_sum: float = 0.0
    cls_conf_count: int = 0
    _best_quality_rank_score: float = field(default=0.0, init=False, repr=False)
    _cached_consensus: TrackConsensusResult | None = field(default=None, init=False, repr=False)

    def predict_bbox(self, target_timestamp: float) -> tuple[float, float, float, float]:
        dt = max(0.0, min(2.0, target_timestamp - self.last_seen_seconds))
        x, y, w, h = self.bbox_xywh
        cx = x + w * 0.5 + self.vx * dt
        cy = y + h * 0.5 + self.vy * dt
        pw = max(0.01, min(1.0, w + self.vw * dt * 0.5))
        ph = max(0.01, min(1.0, h + self.vh * dt * 0.5))
        px = max(0.0, min(1.0 - pw, cx - pw * 0.5))
        py = max(0.0, min(1.0 - ph, cy - ph * 0.5))
        return (px, py, pw, ph)

    def update(
        self,
        *,
        bbox_xywh: tuple[float, float, float, float],
        frame_index: int,
        timestamp_seconds: float,
        species_label: str,
        common_name: str | None,
        scientific_name: str | None,
        species_confidence: float,
        needs_review: bool,
        detector_confidence: float | None = None,
        classification_confidence: float | None = None,
        taxonomic_rank: str | None = None,
        classification_status: str | None = None,
        crop_quality_score: float = 1.0,
        blur_score: float | None = None,
        taxonomy_id: str | None = None,
        taxonomic_hierarchy: dict[str, Any] | None = None,
        original_prediction: str | None = None,
        top_candidates: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None = None,
        raw_confidence: float | None = None,
        calibrated_confidence: float | None = None,
        sharpness_score: float | None = None,
    ) -> None:
        dt = timestamp_seconds - self.last_seen_seconds
        if dt > 1e-4:
            old_x, old_y, old_w, old_h = self.bbox_xywh
            new_x, new_y, new_w, new_h = bbox_xywh
            obs_vx = ((new_x + new_w * 0.5) - (old_x + old_w * 0.5)) / dt
            obs_vy = ((new_y + new_h * 0.5) - (old_y + old_h * 0.5)) / dt
            obs_vw = (new_w - old_w) / dt
            obs_vh = (new_h - old_h) / dt
            alpha = 0.45
            self.vx = (1.0 - alpha) * self.vx + alpha * obs_vx
            self.vy = (1.0 - alpha) * self.vy + alpha * obs_vy
            self.vw = (1.0 - alpha) * self.vw + alpha * obs_vw
            self.vh = (1.0 - alpha) * self.vh + alpha * obs_vh

        self.bbox_xywh = bbox_xywh
        self.last_seen_seconds = timestamp_seconds
        self.last_frame_index = frame_index
        self.frame_count += 1
        self.confidence_sum += species_confidence
        self.last_needs_review = needs_review

        if detector_confidence is not None:
            det_val = max(0.0, min(1.0, float(detector_confidence)))
            self.detector_conf_sum += det_val
            self.detector_conf_max = max(self.detector_conf_max, det_val)
        if classification_confidence is not None:
            self.cls_conf_sum += max(0.0, min(1.0, float(classification_confidence)))
            self.cls_conf_count += 1

        self.max_confidence = max(self.max_confidence, species_confidence)
        rank_score = float(species_confidence) * max(0.25, float(crop_quality_score or 1.0))
        if blur_score is not None and blur_score < 20.0:
            rank_score *= 0.55
        if not needs_review:
            rank_score += 0.15
        if rank_score >= self._best_quality_rank_score:
            self._best_quality_rank_score = rank_score
            self.best_frame_index = frame_index
            self.best_timestamp_seconds = timestamp_seconds

        self.record_species_vote(
            species_label=species_label,
            common_name=common_name,
            scientific_name=scientific_name,
            confidence=species_confidence,
            needs_review=needs_review,
            frame_index=frame_index,
            timestamp_seconds=timestamp_seconds,
            detector_confidence=detector_confidence,
            classification_confidence=classification_confidence,
            taxonomic_rank=taxonomic_rank,
            classification_status=classification_status,
            crop_quality_score=crop_quality_score,
            blur_score=blur_score,
            taxonomy_id=taxonomy_id,
            taxonomic_hierarchy=taxonomic_hierarchy,
            original_prediction=original_prediction,
            top_candidates=top_candidates,
            raw_confidence=raw_confidence,
            calibrated_confidence=calibrated_confidence,
            sharpness_score=sharpness_score,
        )

    def record_species_vote(
        self,
        *,
        species_label: str,
        common_name: str | None,
        scientific_name: str | None,
        confidence: float,
        needs_review: bool,
        frame_index: int | None = None,
        timestamp_seconds: float | None = None,
        detector_confidence: float | None = None,
        classification_confidence: float | None = None,
        taxonomic_rank: str | None = None,
        classification_status: str | None = None,
        crop_quality_score: float = 1.0,
        blur_score: float | None = None,
        taxonomy_id: str | None = None,
        taxonomic_hierarchy: dict[str, Any] | None = None,
        original_prediction: str | None = None,
        top_candidates: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None = None,
        raw_confidence: float | None = None,
        calibrated_confidence: float | None = None,
        sharpness_score: float | None = None,
    ) -> None:
        label = (species_label or "Unknown / Needs Review").strip()
        quality_w = max(0.20, min(1.0, float(crop_quality_score or 1.0)))
        weight = max(0.05, float(confidence)) * quality_w * (0.35 if needs_review else 1.0)
        self.species_votes[label] = self.species_votes.get(label, 0.0) + weight
        if label not in self.species_meta or (common_name and not self.species_meta[label][0]):
            self.species_meta[label] = (common_name, scientific_name, needs_review)

        cands_tuple = (
            tuple(dict(c) for c in top_candidates if isinstance(c, dict))
            if top_candidates
            else ()
        )
        self.observations.append(
            TrackClassificationObservation(
                frame_index=frame_index if frame_index is not None else self.last_frame_index,
                timestamp_seconds=(
                    timestamp_seconds if timestamp_seconds is not None else self.last_seen_seconds
                ),
                species_label=label,
                common_name=common_name,
                scientific_name=scientific_name,
                taxonomic_rank=taxonomic_rank,
                classification_status=classification_status,
                detector_confidence=(
                    float(detector_confidence) if detector_confidence is not None else float(confidence)
                ),
                classification_confidence=classification_confidence,
                species_confidence=float(confidence),
                crop_quality_score=quality_w,
                blur_score=blur_score,
                needs_review=needs_review,
                taxonomy_id=taxonomy_id,
                taxonomic_hierarchy=taxonomic_hierarchy,
                original_prediction=original_prediction,
                top_candidates=cands_tuple,
                raw_confidence=float(raw_confidence) if raw_confidence is not None else None,
                calibrated_confidence=(
                    float(calibrated_confidence) if calibrated_confidence is not None else None
                ),
                sharpness_score=float(sharpness_score) if sharpness_score is not None else blur_score,
            )
        )
        self._cached_consensus = None

    def consensus_result(self) -> TrackConsensusResult:
        if self._cached_consensus is not None:
            return self._cached_consensus
        if self.observations:
            self._cached_consensus = aggregate_track_taxonomy(self.observations)
            return self._cached_consensus
        best_label = (
            max(self.species_votes.items(), key=lambda kv: kv[1])[0]
            if self.species_votes
            else "Unknown / Needs Review"
        )
        common_name, scientific_name, needs_review = self.species_meta.get(
            best_label, (None, None, True)
        )
        self._cached_consensus = TrackConsensusResult(
            species_label=best_label,
            common_name=common_name,
            scientific_name=scientific_name,
            taxonomic_rank="unknown" if needs_review else "species",
            classification_status="needs_review" if needs_review else "species_confirmed",
            needs_review=needs_review,
            track_confidence=round(min(1.0, max(0.0, self.max_confidence)), 4),
            taxonomy_id=None,
            taxonomic_hierarchy={},
            original_prediction=common_name or best_label,
            vote_breakdown=[],
            uncertainty_reason=None,
        )
        return self._cached_consensus

    def consensus_species(self) -> tuple[str, str | None, str | None, bool]:
        cons = self.consensus_result()
        return (cons.species_label, cons.common_name, cons.scientific_name, cons.needs_review)

    def to_summary_dict(self) -> dict[str, Any]:
        cons = self.consensus_result()
        raw_avg_conf = self.confidence_sum / max(1, self.frame_count)
        avg_conf = cons.track_confidence if (self.observations and cons.track_confidence > 0.0) else raw_avg_conf
        avg_cls_conf = (
            round(min(1.0, max(0.0, self.cls_conf_sum / self.cls_conf_count)), 4)
            if self.cls_conf_count > 0
            else None
        )
        avg_det_conf = (
            round(min(1.0, max(0.0, self.detector_conf_sum / max(1, self.frame_count))), 4)
            if self.detector_conf_max > 0
            else None
        )
        return {
            "track_id": self.track_id,
            "category": self.category,
            "species_label": cons.species_label,
            "common_name": cons.common_name,
            "scientific_name": cons.scientific_name,
            "taxonomic_rank": cons.taxonomic_rank,
            "classification_status": cons.classification_status,
            "taxonomy_id": cons.taxonomy_id,
            "taxonomic_hierarchy": cons.taxonomic_hierarchy,
            "original_prediction": cons.original_prediction,
            "uncertainty_reason": cons.uncertainty_reason,
            "first_seen_seconds": round(self.first_seen_seconds, 3),
            "last_seen_seconds": round(self.last_seen_seconds, 3),
            "duration_seconds": round(max(0.0, self.last_seen_seconds - self.first_seen_seconds), 3),
            "frame_count": self.frame_count,
            "avg_confidence": round(min(1.0, max(0.0, avg_conf)), 4),
            "max_confidence": round(min(1.0, max(0.0, self.max_confidence)), 4),
            "track_confidence": round(min(1.0, max(0.0, cons.track_confidence)), 4),
            "classification_confidence": (
                cons.calibrated_confidence if cons.calibrated_confidence is not None else avg_cls_conf
            ),
            "raw_confidence": cons.raw_confidence,
            "calibrated_confidence": cons.calibrated_confidence,
            "confidence_tier": cons.confidence_tier,
            "supporting_frames_count": cons.supporting_frames_count,
            "detector_confidence": avg_det_conf,
            "needs_review": cons.needs_review,
            "best_frame_index": self.best_frame_index,
            "best_timestamp_seconds": round(self.best_timestamp_seconds, 3),
            "vote_breakdown": cons.vote_breakdown,
        }


@dataclass(frozen=True)
class TrackedDetectionEvent:
    track_id: int
    frame_index: int
    timestamp_seconds: float
    category: str
    species_label: str
    common_name: str | None
    scientific_name: str | None
    detector_confidence: float
    species_confidence: float
    needs_review: bool
    bbox: dict[str, Any]
    is_track_first_seen: bool
    classification_confidence: float | None = None
    taxonomic_rank: str | None = None
    classification_status: str | None = None
    taxonomy_id: str | None = None
    taxonomic_hierarchy: dict[str, Any] | None = None
    original_prediction: str | None = None
    uncertainty_reason: str | None = None
    raw_confidence: float | None = None
    calibrated_confidence: float | None = None
    confidence_tier: str | None = None


class ByteTrackWildlifeTracker:
    """ByteTrack two-stage association tracker with O(1) hash map active/lost track indexing."""

    tracker_name = "ByteTrack (IoU + Motion)"

    def __init__(
        self,
        *,
        high_conf_threshold: float = 0.45,
        low_conf_threshold: float = 0.20,
        iou_threshold: float = 0.25,
        max_lost_seconds: float = 2.5,
    ) -> None:
        self.high_conf_threshold = high_conf_threshold
        self.low_conf_threshold = low_conf_threshold
        self.iou_threshold = iou_threshold
        self.max_lost_seconds = max_lost_seconds

        self._next_track_id = 1
        # Hash maps for O(1) track lookup and management
        self.active_tracks: dict[int, TrackState] = {}
        self.lost_tracks: dict[int, TrackState] = {}
        self.finished_tracks: dict[int, TrackState] = {}

    @staticmethod
    def _extract_xywh(det: dict[str, Any]) -> tuple[float, float, float, float]:
        bbox = det.get("bbox") or {}
        return (
            float(bbox.get("xmin", 0.0)),
            float(bbox.get("ymin", 0.0)),
            float(bbox.get("width", 0.0)),
            float(bbox.get("height", 0.0)),
        )

    def _pair_cost(
        self,
        track: TrackState,
        det: dict[str, Any],
        timestamp_seconds: float,
    ) -> float:
        """Combined IoU + normalized center proximity cost (lower is better)."""
        det_cat = str(det.get("category") or "animal").lower()
        if det_cat != track.category:
            return 1.0

        track_consensus = track.consensus_result()
        track_label = (
            track_consensus.scientific_name
            or track_consensus.common_name
            or track_consensus.species_label
        )
        det_label = str(
            det.get("scientific_name")
            or det.get("common_name")
            or det.get("species_label")
            or ""
        )
        if track_label and det_label:
            track_family, _ = normalize_species_family_universal(track_label)
            det_family, _ = normalize_species_family_universal(det_label)
            if track_family not in {"unknown", det_family} and det_family != "unknown":
                return 1.0

        pred_box = track.predict_bbox(timestamp_seconds)
        det_box = self._extract_xywh(det)
        iou = compute_iou_xywh(pred_box, det_box)

        # Normalized center distance assists continuity across lower sampling FPS (e.g. 1-2 fps)
        pcx = pred_box[0] + pred_box[2] * 0.5
        pcy = pred_box[1] + pred_box[3] * 0.5
        dcx = det_box[0] + det_box[2] * 0.5
        dcy = det_box[1] + det_box[3] * 0.5
        center_dist = math.hypot(pcx - dcx, pcy - dcy)
        diag = max(0.05, math.hypot(max(pred_box[2], det_box[2]), max(pred_box[3], det_box[3])))
        norm_dist = center_dist / diag

        if iou >= self.iou_threshold:
            return max(0.0, 1.0 - iou)
        # Allow motion-consistent match when animal moved slightly faster than overlap between sampled frames
        if norm_dist <= 0.85:
            proximity_score = max(0.0, 1.0 - norm_dist) * 0.45
            blended = max(iou, proximity_score)
            return max(0.0, 1.0 - blended)
        return 1.0

    def _match_tracks(
        self,
        tracks: list[TrackState],
        detections: list[dict[str, Any]],
        timestamp_seconds: float,
        max_cost: float,
    ) -> tuple[list[tuple[TrackState, dict[str, Any]]], list[TrackState], list[dict[str, Any]]]:
        if not tracks or not detections:
            return [], list(tracks), list(detections)

        cost_matrix = np.ones((len(tracks), len(detections)), dtype=np.float64)
        for r, trk in enumerate(tracks):
            for c, det in enumerate(detections):
                cost_matrix[r, c] = self._pair_cost(trk, det, timestamp_seconds)

        pairs = _solve_linear_assignment(cost_matrix)
        matched: list[tuple[TrackState, dict[str, Any]]] = []
        matched_t: set[int] = set()
        matched_d: set[int] = set()
        for r, c in pairs:
            if cost_matrix[r, c] <= max_cost:
                matched.append((tracks[r], detections[c]))
                matched_t.add(r)
                matched_d.add(c)

        unmatched_tracks = [t for idx, t in enumerate(tracks) if idx not in matched_t]
        unmatched_dets = [d for idx, d in enumerate(detections) if idx not in matched_d]
        return matched, unmatched_tracks, unmatched_dets

    @staticmethod
    def _extract_det_classification(det: dict[str, Any]) -> tuple[float, float | None, float, float, float | None]:
        det_conf = float(det.get("detector_confidence") or 0.0)
        cls_raw = det.get("classification_confidence")
        sp_raw = det.get("species_confidence")
        cls_conf: float | None = (
            float(cls_raw)
            if cls_raw is not None
            else (float(sp_raw) if sp_raw is not None else None)
        )
        sp_conf = float(sp_raw) if sp_raw is not None else (float(cls_raw) if cls_raw is not None else 0.0)
        crop_q_meta = det.get("crop_quality")
        crop_q = (
            float(crop_q_meta.get("quality_score", 1.0))
            if isinstance(crop_q_meta, dict)
            else float(det.get("crop_quality_score") or 1.0)
        )
        blur_sc = (
            crop_q_meta.get("blur_score")
            if isinstance(crop_q_meta, dict)
            else det.get("blur_score")
        )
        return (det_conf, cls_conf, sp_conf, crop_q, float(blur_sc) if blur_sc is not None else None)

    def _spawn_track(
        self,
        det: dict[str, Any],
        frame_index: int,
        timestamp_seconds: float,
    ) -> TrackState:
        tid = self._next_track_id
        self._next_track_id += 1
        cat = str(det.get("category") or "animal").lower()
        det_conf, cls_conf, sp_conf, crop_q, blur_sc = self._extract_det_classification(det)
        species_label = str(det.get("species_label") or "Unknown / Needs Review")
        common_name = det.get("common_name")
        scientific_name = det.get("scientific_name")
        needs_review = bool(det.get("needs_review", False))

        track = TrackState(
            track_id=tid,
            category=cat,
            bbox_xywh=self._extract_xywh(det),
            first_seen_seconds=timestamp_seconds,
            last_seen_seconds=timestamp_seconds,
            first_frame_index=frame_index,
            last_frame_index=frame_index,
            best_frame_index=frame_index,
            best_timestamp_seconds=timestamp_seconds,
            max_confidence=sp_conf,
            confidence_sum=sp_conf,
            frame_count=1,
            last_needs_review=needs_review,
            detector_conf_sum=det_conf,
            detector_conf_max=det_conf,
            cls_conf_sum=cls_conf if cls_conf is not None else 0.0,
            cls_conf_count=1 if cls_conf is not None else 0,
        )
        init_rank_score = float(sp_conf) * max(0.25, float(crop_q or 1.0))
        if blur_sc is not None and blur_sc < 20.0:
            init_rank_score *= 0.55
        if not needs_review:
            init_rank_score += 0.15
        track._best_quality_rank_score = init_rank_score
        track.record_species_vote(
            species_label=species_label,
            common_name=common_name,
            scientific_name=scientific_name,
            confidence=sp_conf,
            needs_review=needs_review,
            frame_index=frame_index,
            timestamp_seconds=timestamp_seconds,
            detector_confidence=det_conf,
            classification_confidence=cls_conf,
            taxonomic_rank=det.get("taxonomic_rank") or det.get("taxonomic_level"),
            classification_status=det.get("classification_status"),
            crop_quality_score=crop_q,
            blur_score=blur_sc,
            taxonomy_id=det.get("taxonomy_id"),
            taxonomic_hierarchy=det.get("taxonomic_hierarchy"),
            original_prediction=det.get("original_prediction"),
            top_candidates=det.get("top_candidates"),
            raw_confidence=det.get("raw_confidence"),
            calibrated_confidence=det.get("calibrated_confidence"),
            sharpness_score=blur_sc,
        )
        self.active_tracks[tid] = track
        return track

    def _to_event(
        self,
        track: TrackState,
        det: dict[str, Any],
        *,
        frame_index: int,
        timestamp_seconds: float,
        is_first_seen: bool,
    ) -> TrackedDetectionEvent:
        cons = track.consensus_result()
        det_conf, cls_conf, sp_conf, _crop_q, _blur_sc = self._extract_det_classification(det)
        return TrackedDetectionEvent(
            track_id=track.track_id,
            frame_index=frame_index,
            timestamp_seconds=round(timestamp_seconds, 3),
            category=track.category,
            species_label=cons.species_label,
            common_name=cons.common_name,
            scientific_name=cons.scientific_name,
            detector_confidence=round(min(1.0, max(0.0, det_conf)), 4),
            species_confidence=round(min(1.0, max(0.0, sp_conf)), 4),
            needs_review=cons.needs_review,
            bbox=dict(det.get("bbox") or {}),
            is_track_first_seen=is_first_seen,
            classification_confidence=round(min(1.0, max(0.0, cls_conf)), 4)
            if cls_conf is not None
            else None,
            taxonomic_rank=cons.taxonomic_rank,
            classification_status=cons.classification_status,
            taxonomy_id=cons.taxonomy_id,
            taxonomic_hierarchy=cons.taxonomic_hierarchy,
            original_prediction=cons.original_prediction,
            uncertainty_reason=cons.uncertainty_reason,
            raw_confidence=cons.raw_confidence,
            calibrated_confidence=cons.calibrated_confidence,
            confidence_tier=cons.confidence_tier,
        )

    def _apply_track_match(
        self,
        trk: TrackState,
        det: dict[str, Any],
        *,
        frame_index: int,
        timestamp_seconds: float,
    ) -> None:
        det_conf, cls_conf, sp_conf, crop_q, blur_sc = self._extract_det_classification(det)
        trk.update(
            bbox_xywh=self._extract_xywh(det),
            frame_index=frame_index,
            timestamp_seconds=timestamp_seconds,
            species_label=str(det.get("species_label") or "Unknown / Needs Review"),
            common_name=det.get("common_name"),
            scientific_name=det.get("scientific_name"),
            species_confidence=sp_conf,
            needs_review=bool(det.get("needs_review", False)),
            detector_confidence=det_conf,
            classification_confidence=cls_conf,
            taxonomic_rank=det.get("taxonomic_rank") or det.get("taxonomic_level"),
            classification_status=det.get("classification_status"),
            crop_quality_score=crop_q,
            blur_score=blur_sc,
            taxonomy_id=det.get("taxonomy_id"),
            taxonomic_hierarchy=det.get("taxonomic_hierarchy"),
            original_prediction=det.get("original_prediction"),
            top_candidates=det.get("top_candidates"),
            raw_confidence=det.get("raw_confidence"),
            calibrated_confidence=det.get("calibrated_confidence"),
            sharpness_score=blur_sc,
        )

    def update(
        self,
        *,
        frame_index: int,
        timestamp_seconds: float,
        detections: list[dict[str, Any]],
    ) -> list[TrackedDetectionEvent]:
        """Processes detections for a single sampled frame and returns tracked events."""
        # Prune expired lost tracks into finished_tracks
        expired_ids = [
            tid
            for tid, trk in self.lost_tracks.items()
            if (timestamp_seconds - trk.last_seen_seconds) > self.max_lost_seconds
        ]
        for tid in expired_ids:
            self.finished_tracks[tid] = self.lost_tracks.pop(tid)

        # Partition detections by detector confidence (ByteTrack core step)
        high_dets: list[dict[str, Any]] = []
        low_dets: list[dict[str, Any]] = []
        for det in detections:
            conf = float(det.get("detector_confidence") or det.get("species_confidence") or 0.0)
            if conf >= self.high_conf_threshold:
                high_dets.append(det)
            elif conf >= self.low_conf_threshold:
                low_dets.append(det)

        events: list[TrackedDetectionEvent] = []
        updated_active_ids: set[int] = set()
        max_cost = 1.0 - max(0.05, self.iou_threshold)

        # Stage 1: Match high-confidence detections to active tracks
        active_list = list(self.active_tracks.values())
        matched_s1, unmatched_active, remaining_high = self._match_tracks(
            active_list, high_dets, timestamp_seconds, max_cost=max_cost
        )
        for trk, det in matched_s1:
            self._apply_track_match(
                trk,
                det,
                frame_index=frame_index,
                timestamp_seconds=timestamp_seconds,
            )
            updated_active_ids.add(trk.track_id)
            events.append(
                self._to_event(
                    trk,
                    det,
                    frame_index=frame_index,
                    timestamp_seconds=timestamp_seconds,
                    is_first_seen=False,
                )
            )

        # Stage 2 (ByteTrack signature): Match low-confidence detections to remaining unmatched active tracks
        matched_s2, still_unmatched_active, _remaining_low = self._match_tracks(
            unmatched_active, low_dets, timestamp_seconds, max_cost=min(0.88, max_cost + 0.12)
        )
        for trk, det in matched_s2:
            self._apply_track_match(
                trk,
                det,
                frame_index=frame_index,
                timestamp_seconds=timestamp_seconds,
            )
            updated_active_ids.add(trk.track_id)
            events.append(
                self._to_event(
                    trk,
                    det,
                    frame_index=frame_index,
                    timestamp_seconds=timestamp_seconds,
                    is_first_seen=False,
                )
            )

        # Move tracks that missed this frame into lost_tracks buffer
        for trk in still_unmatched_active:
            self.active_tracks.pop(trk.track_id, None)
            self.lost_tracks[trk.track_id] = trk

        # Stage 3: Re-associate remaining high-confidence detections with recently lost tracks
        lost_list = list(self.lost_tracks.values())
        matched_s3, _still_lost, new_high_dets = self._match_tracks(
            lost_list, remaining_high, timestamp_seconds, max_cost=min(0.88, max_cost + 0.10)
        )
        for trk, det in matched_s3:
            self.lost_tracks.pop(trk.track_id, None)
            self.active_tracks[trk.track_id] = trk
            self._apply_track_match(
                trk,
                det,
                frame_index=frame_index,
                timestamp_seconds=timestamp_seconds,
            )
            updated_active_ids.add(trk.track_id)
            events.append(
                self._to_event(
                    trk,
                    det,
                    frame_index=frame_index,
                    timestamp_seconds=timestamp_seconds,
                    is_first_seen=False,
                )
            )

        # Spawn new stable tracks for remaining high-confidence detections
        for det in new_high_dets:
            new_trk = self._spawn_track(det, frame_index, timestamp_seconds)
            events.append(
                self._to_event(
                    new_trk,
                    det,
                    frame_index=frame_index,
                    timestamp_seconds=timestamp_seconds,
                    is_first_seen=True,
                )
            )

        events.sort(key=lambda e: e.track_id)
        return events

    def finalize(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Returns ``(tracks_summary, species_summary)`` deduplicated by unique ``track_id``."""
        all_tracks_map: dict[int, TrackState] = {}
        all_tracks_map.update(self.finished_tracks)
        all_tracks_map.update(self.lost_tracks)
        all_tracks_map.update(self.active_tracks)

        ordered_tracks = [all_tracks_map[tid] for tid in sorted(all_tracks_map.keys())]
        tracks_summary = [trk.to_summary_dict() for trk in ordered_tracks]

        # Aggregate species-wise summary using unique track IDs (never double-counting frames)
        species_buckets: dict[str, dict[str, Any]] = {}
        for trk_sum in tracks_summary:
            if trk_sum["category"] != "animal":
                continue
            label = trk_sum["species_label"]
            bucket = species_buckets.get(label)
            if bucket is None:
                bucket = {
                    "species_label": label,
                    "common_name": trk_sum.get("common_name"),
                    "scientific_name": trk_sum.get("scientific_name"),
                    "taxonomic_rank": trk_sum.get("taxonomic_rank"),
                    "classification_status": trk_sum.get("classification_status"),
                    "taxonomy_id": trk_sum.get("taxonomy_id"),
                    "taxonomic_hierarchy": trk_sum.get("taxonomic_hierarchy"),
                    "unique_count": 0,
                    "total_appearances": 0,
                    "conf_weighted_sum": 0.0,
                    "max_confidence": 0.0,
                    "first_seen_seconds": trk_sum["first_seen_seconds"],
                    "last_seen_seconds": trk_sum["last_seen_seconds"],
                    "track_ids": [],
                }
                species_buckets[label] = bucket

            bucket["unique_count"] += 1
            bucket["total_appearances"] += int(trk_sum["frame_count"])
            bucket["conf_weighted_sum"] += float(trk_sum["avg_confidence"]) * int(trk_sum["frame_count"])
            bucket["max_confidence"] = max(bucket["max_confidence"], float(trk_sum["max_confidence"]))
            bucket["first_seen_seconds"] = min(bucket["first_seen_seconds"], float(trk_sum["first_seen_seconds"]))
            bucket["last_seen_seconds"] = max(bucket["last_seen_seconds"], float(trk_sum["last_seen_seconds"]))
            bucket["track_ids"].append(int(trk_sum["track_id"]))

        species_summary: list[dict[str, Any]] = []
        for bucket in species_buckets.values():
            avg_conf = bucket["conf_weighted_sum"] / max(1, bucket["total_appearances"])
            species_summary.append(
                {
                    "species_label": bucket["species_label"],
                    "common_name": bucket["common_name"],
                    "scientific_name": bucket["scientific_name"],
                    "taxonomic_rank": bucket["taxonomic_rank"],
                    "classification_status": bucket["classification_status"],
                    "taxonomy_id": bucket["taxonomy_id"],
                    "taxonomic_hierarchy": bucket["taxonomic_hierarchy"],
                    "unique_count": bucket["unique_count"],
                    "total_appearances": bucket["total_appearances"],
                    "avg_confidence": round(min(1.0, max(0.0, avg_conf)), 4),
                    "max_confidence": round(min(1.0, max(0.0, bucket["max_confidence"])), 4),
                    "first_seen_seconds": round(bucket["first_seen_seconds"], 3),
                    "last_seen_seconds": round(bucket["last_seen_seconds"], 3),
                    "track_ids": sorted(bucket["track_ids"]),
                }
            )

        species_summary.sort(
            key=lambda item: (
                item.get("taxonomic_rank") not in {None, "unknown"}
                and item.get("species_label") not in {"Unknown / Needs Review", "Unknown Animal"},
                item["unique_count"],
                item["max_confidence"],
                item["total_appearances"],
            ),
            reverse=True,
        )
        return tracks_summary, species_summary
