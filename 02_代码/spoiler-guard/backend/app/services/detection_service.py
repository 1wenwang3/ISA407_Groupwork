"""批量检测服务。

两条路径：
  - 请求里带了 episode_no（观众在第几集）→ 走进度感知检测器，
    用事件库定位剧情阶段，再和观众进度比，给出 is_spoiler 与 spoiler_time_ms；
  - 没带 episode_no → 仍然返回 pending，扩展端按「不可遮」处理（向后兼容）。

检测器初始化失败（例如阶段表缺失）时不抛 500，而是整体退回 pending 并写明原因，
这样扩展不会因为后端数据问题把整页弹幕乱遮。
"""

from __future__ import annotations

import logging

from app.core.config import settings
from app.schemas.detection import (
    BatchDetectionRequest,
    BatchDetectionResponse,
    DetectionResult,
)

logger = logging.getLogger(__name__)


class DetectionService:
    def __init__(self) -> None:
        self._detector = None
        self._detector_error: str | None = None
        self._loaded = False

    def _get_detector(self):
        if self._loaded:
            return self._detector
        self._loaded = True
        try:
            from app.services.progress_detector import ProgressDetector

            self._detector = ProgressDetector(
                stage_table_path=settings.stage_table_path,
                min_similarity=settings.stage_min_similarity,
            )
            logger.info("进度检测器就绪：%s（%d 个阶段）",
                        self._detector.stage_file, len(self._detector.stages))
        except Exception as exc:  # 数据缺失/格式错误都不该让接口 500
            self._detector_error = f"{type(exc).__name__}: {exc}"
            logger.warning("进度检测器初始化失败，退回 pending：%s", self._detector_error)
        return self._detector

    def detect_batch(self, request: BatchDetectionRequest) -> BatchDetectionResponse:
        detector = self._get_detector()
        results: list[DetectionResult] = []
        pending_count = error_count = 0

        for item in request.items:
            if detector is None or request.episode_no is None:
                pending_count += 1
                if detector is None:
                    reason = f"detector_unavailable:{self._detector_error or 'unknown'}"
                else:
                    reason = "missing_episode_no"
                results.append(DetectionResult(
                    client_content_id=item.client_id,
                    is_spoiler=False,
                    spoiler_time_ms=None,
                    confidence=0.0,
                    status="pending",
                    error=None,
                    reason=reason,
                ))
                continue

            try:
                verdict = detector.detect(
                    item.text, request.episode_no, item.video_time_ms
                )
            except Exception as exc:  # 单条失败不影响整批
                error_count += 1
                results.append(DetectionResult(
                    client_content_id=item.client_id,
                    is_spoiler=False,
                    spoiler_time_ms=None,
                    confidence=0.0,
                    status="error",
                    error=f"{type(exc).__name__}: {exc}",
                    reason=None,
                ))
                continue

            results.append(DetectionResult(
                client_content_id=item.client_id,
                is_spoiler=verdict.is_spoiler,
                spoiler_time_ms=verdict.spoiler_time_ms,
                confidence=min(1.0, max(0.0, verdict.confidence)),
                status="ok",
                error=None,
                reason=verdict.reason,
            ))

        return BatchDetectionResponse(
            results=results,
            processed_count=len(results),
            pending_count=pending_count,
            unsupported_count=0,
            error_count=error_count,
        )