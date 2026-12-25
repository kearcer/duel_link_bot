from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2
import numpy as np


class TemplateMatcher:
    """Match an ROI template against its scaled fixed ROI in a screenshot."""

    def __init__(self, grayscale: bool = True) -> None:
        self.grayscale = grayscale
        self._template_cache: dict[str, np.ndarray] = {}
        self._scaled_cache: dict[tuple[str, int, int, bool], np.ndarray] = {}

    @staticmethod
    def _image(value: Any) -> np.ndarray:
        if isinstance(value, np.ndarray):
            image = value.copy()
        elif isinstance(value, (str, Path)):
            image = cv2.imdecode(np.fromfile(str(value), dtype=np.uint8), cv2.IMREAD_COLOR)
        else:
            image = cv2.cvtColor(np.asarray(value.convert("RGB")), cv2.COLOR_RGB2BGR)
        if image is None or image.size == 0:
            raise ValueError("image could not be loaded")
        return image

    def _load_template(self, template: Any) -> tuple[str | None, np.ndarray]:
        if isinstance(template, (str, Path)):
            key = str(Path(template))
            cached = self._template_cache.get(key)
            if cached is not None:
                return key, cached
            needle = self._image(template)
            self._template_cache[key] = needle
            return key, needle
        return None, self._image(template)

    @staticmethod
    def _matcher_config(config: dict[str, Any]) -> dict[str, Any]:
        matcher = dict(config.get("matcher", {}))
        matcher.setdefault("method", "TM_CCOEFF_NORMED")
        matcher.setdefault("grayscale", config.get("grayscale", True))
        matcher.setdefault("threshold", config.get("threshold", 0.85))
        matcher.setdefault("search_mode", config.get("search_mode", "fixed_roi"))
        return matcher

    @staticmethod
    def _crop_search(screenshot: Any, x: int, y: int, right: int, bottom: int) -> np.ndarray:
        if isinstance(screenshot, np.ndarray):
            return screenshot[y:bottom, x:right].copy()
        if isinstance(screenshot, (str, Path)):
            return TemplateMatcher._image(screenshot)[y:bottom, x:right]
        # Crop PIL Image directly before RGB->BGR conversion to avoid converting the full 720x1280 frame.
        cropped = screenshot.crop((x, y, right, bottom))
        if cropped.mode != "RGB":
            cropped = cropped.convert("RGB")
        return cv2.cvtColor(np.asarray(cropped), cv2.COLOR_RGB2BGR)

    def match(
        self,
        screenshot: Any,
        template: Any,
        config: dict[str, Any],
        threshold: float | None = None,
        render_preview: bool = True,
    ) -> dict[str, Any]:
        matcher = self._matcher_config(config)
        if matcher["method"] != "TM_CCOEFF_NORMED":
            raise ValueError("only TM_CCOEFF_NORMED is supported in the first template matcher")
        if matcher["search_mode"] != "fixed_roi":
            raise ValueError("only fixed_roi search mode is supported in the first template matcher")

        tpl_key, needle = self._load_template(template)
        original_template_size = {"width": int(needle.shape[1]), "height": int(needle.shape[0])}
        if isinstance(screenshot, np.ndarray):
            screen_h, screen_w = int(screenshot.shape[0]), int(screenshot.shape[1])
            screen_full = screenshot.copy() if render_preview else None
        elif isinstance(screenshot, (str, Path)):
            screen_full = self._image(screenshot)
            screen_h, screen_w = int(screen_full.shape[0]), int(screen_full.shape[1])
        else:
            screen_w, screen_h = int(screenshot.width), int(screenshot.height)
            screen_full = self._image(screenshot) if render_preview else None

        base = config.get("base_resolution", {})
        base_width = int(base.get("width", screen_w))
        base_height = int(base.get("height", screen_h))
        if base_width <= 0 or base_height <= 0:
            raise ValueError("base resolution must be positive")

        scale_x = screen_w / base_width
        scale_y = screen_h / base_height
        roi = config["roi"]
        x = round(int(roi["x"]) * scale_x)
        y = round(int(roi["y"]) * scale_y)
        width = max(1, round(int(roi["width"]) * scale_x))
        height = max(1, round(int(roi["height"]) * scale_y))
        x, y = max(0, x), max(0, y)
        right, bottom = min(screen_w, x + width), min(screen_h, y + height)
        search = (
            screen_full[y:bottom, x:right]
            if screen_full is not None
            else self._crop_search(screenshot, x, y, right, bottom)
        )
        if search.size == 0:
            raise ValueError("scaled ROI is outside the screenshot")

        search_size = {"width": int(search.shape[1]), "height": int(search.shape[0])}
        target_size = (max(1, round(needle.shape[1] * scale_x)), max(1, round(needle.shape[0] * scale_y)))
        resized = target_size != (needle.shape[1], needle.shape[0])
        grayscale = bool(matcher.get("grayscale", self.grayscale))

        scaled_cache_key = (tpl_key, target_size[0], target_size[1], grayscale) if tpl_key else None
        match_needle = self._scaled_cache.get(scaled_cache_key) if scaled_cache_key else None
        if match_needle is None:
            if resized:
                interpolation = cv2.INTER_AREA if target_size[0] < needle.shape[1] else cv2.INTER_LINEAR
                needle_scaled = cv2.resize(needle, target_size, interpolation=interpolation)
            else:
                needle_scaled = needle
            match_needle = (
                cv2.cvtColor(needle_scaled, cv2.COLOR_BGR2GRAY)
                if grayscale and needle_scaled.ndim == 3
                else needle_scaled
            )
            if scaled_cache_key is not None:
                self._scaled_cache[scaled_cache_key] = match_needle

        if match_needle.shape[1] > search.shape[1] or match_needle.shape[0] > search.shape[0]:
            raise ValueError("scaled template is larger than the fixed ROI")

        haystack = cv2.cvtColor(search, cv2.COLOR_BGR2GRAY) if grayscale and search.ndim == 3 else search
        result = cv2.matchTemplate(haystack, match_needle, cv2.TM_CCOEFF_NORMED)
        _, score, _, location = cv2.minMaxLoc(result)
        score = float(score)
        threshold = float(matcher.get("threshold", 0.85) if threshold is None else threshold)
        matched_crop = haystack[
            location[1]:location[1] + match_needle.shape[0],
            location[0]:location[0] + match_needle.shape[1],
        ]
        gray_mean = float(matched_crop.mean())
        min_gray_mean = matcher.get("min_gray_mean")
        max_gray_mean = matcher.get("max_gray_mean")
        brightness_matched = (
            (min_gray_mean is None or gray_mean >= float(min_gray_mean))
            and (max_gray_mean is None or gray_mean <= float(max_gray_mean))
        )
        matched = score >= threshold and brightness_matched
        match_location = {"x": x + location[0], "y": y + location[1]}
        click = config.get("click", {})
        if click.get("mode") == "none":
            click_point = None
        elif click.get("mode") == "custom" and "x" in click and "y" in click:
            click_point = {"x": round(int(click["x"]) * scale_x), "y": round(int(click["y"]) * scale_y)}
        else:
            click_point = {"x": match_location["x"] + target_size[0] // 2, "y": match_location["y"] + target_size[1] // 2}

        preview = None
        if render_preview and screen_full is not None:
            preview = screen_full.copy()
            color = (0, 200, 0) if matched else (0, 0, 255)
            cv2.rectangle(
                preview,
                (match_location["x"], match_location["y"]),
                (match_location["x"] + target_size[0] - 1, match_location["y"] + target_size[1] - 1),
                color,
                2,
            )
            if click_point:
                cv2.drawMarker(preview, (click_point["x"], click_point["y"]), color, cv2.MARKER_CROSS, 14, 2)
            cv2.putText(
                preview,
                f"score={score:.4f} threshold={threshold:.4f} gray={gray_mean:.1f} {'MATCH' if matched else 'NO MATCH'}",
                (8, 24),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                color,
                2,
                cv2.LINE_AA,
            )
        return {
            "matched": matched,
            "should_click": matched and click_point is not None,
            "score": score,
            "threshold": threshold,
            "gray_mean": gray_mean,
            "min_gray_mean": min_gray_mean,
            "max_gray_mean": max_gray_mean,
            "match_location": match_location if matched else None,
            "best_location": match_location,
            "click_point": click_point if matched else None,
            "resized": resized,
            "original_template_size": original_template_size,
            "template_size": {"width": int(target_size[0]), "height": int(target_size[1])},
            "search_size": search_size,
            "grayscale": grayscale,
            "method": "TM_CCOEFF_NORMED",
            "mode": "fixed_roi",
            "debug_preview": preview,
        }
