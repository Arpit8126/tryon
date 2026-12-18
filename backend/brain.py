"""
Garment Brain Intelligence Module for Try On.
Analyzes garment metadata, URLs, and images to infer:
- Category: upper | lower | dress
- Silhouette & Fit: skinny | slim | regular | relaxed | oversized
- Garment Photo Type: model | flat-lay
- Execution Plan: which body regions change and which stay preserved
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, asdict
from typing import Literal, Optional
from PIL import Image

CategoryType = Literal["upper", "lower", "dress"]
FitType = Literal["skinny", "slim", "regular", "relaxed", "oversized"]
PhotoType = Literal["model", "flat-lay"]


UPPER_KEYWORDS = [
    "t-shirt", "tshirt", "tee", "shirt", "top", "blouse", "kurti", "kurta",
    "hoodie", "sweatshirt", "sweater", "pullover", "cardigan", "jacket",
    "blazer", "coat", "trench", "crop top", "camisole", "tank top", "tank",
    "polo", "tunic", "shrug", "overshirt", "henley", "bodysuit", "vest",
    "waistcoat", "jersey", "corset", "bralette", "turtleneck", "upper",
]

LOWER_KEYWORDS = [
    "jeans", "trousers", "trouser", "pants", "pant", "chino", "chinos",
    "jogger", "joggers", "sweatpants", "track pants", "trackpant", "shorts",
    "skirt", "miniskirt", "maxi skirt", "midi skirt", "palazzo", "leggings",
    "legging", "jeggings", "jegging", "culottes", "culotte", "cargo", "cargos",
    "dhoti", "salwar", "churidar", "bottom", "lower", "slacks", "capri",
]

DRESS_KEYWORDS = [
    "dress", "gown", "jumpsuit", "romper", "playsuit", "dungaree",
    "one-piece", "one piece", "saree", "sari", "lehenga", "anarkali",
    "co-ord", "coord", "suit set", "kurta set", "tracksuit", "maxi",
    "midi dress", "mini dress", "bodycon dress", "sundress", "kaftan",
    "abayas", "abaya", "overalls",
]

FIT_RULES: list[tuple[FitType, list[str], str]] = [
    (
        "skinny",
        [
            "skinny", "super skinny", "bodycon", "body-con", "figure-hugging",
            "figure hugging", "second skin", "second-skin", "compression",
            "tight fit", "tight-fit", "contour", "sculpt", "pencil", "jeggings",
        ],
        "Tailored skinny & body-hugging drape following natural contours",
    ),
    (
        "slim",
        [
            "slim", "slim fit", "slim-fit", "tailored", "fitted", "tapered",
            "structured", "smart fit", "athletic fit", "muscle fit",
        ],
        "Clean slim-tailored silhouette close to the frame without bagging",
    ),
    (
        "oversized",
        [
            "oversized", "over-sized", "baggy", "boxy", "boyfriend",
            "drop shoulder", "drop-shoulder", "wide leg", "wide-leg",
            "super loose", "slouchy", "balloon", "flared", "palazzo", "a-line",
            "kaftan", "flowy",
        ],
        "Generous oversized / wide drape with natural extra fabric volume",
    ),
    (
        "relaxed",
        [
            "relaxed", "loose", "loose fit", "loose-fit", "comfort fit",
            "comfort-fit", "easy fit", "straight fit", "straight-leg",
            "casual fit", "draped", "breezy",
        ],
        "Relaxed effortless drape with comfortable breathing room",
    ),
]


@dataclass
class GarmentAnalysis:
    category: CategoryType
    category_confidence: float
    fit: FitType
    fit_rationale: str
    photo_type: PhotoType
    garment_description: str
    recommended_segmentation_free: bool
    recommended_guidance_scale: float

    def to_dict(self) -> dict:
        return asdict(self)


def _score_keywords(text: str, keywords: list[str]) -> tuple[int, list[str]]:
    hits = []
    score = 0
    for kw in keywords:
        # Word-boundary aware match so 'shirt' doesn't match 'skirt'
        pattern = r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])"
        if re.search(pattern, text):
            hits.append(kw)
            # Multi-word phrases are stronger signals
            score += 2 if (" " in kw or "-" in kw) else 1
    return score, hits


def detect_category(text: str, fallback: CategoryType = "upper") -> tuple[CategoryType, float]:
    normalized = re.sub(r"[_/|+]+", " ", text.lower())

    dress_score, _ = _score_keywords(normalized, DRESS_KEYWORDS)
    lower_score, _ = _score_keywords(normalized, LOWER_KEYWORDS)
    upper_score, _ = _score_keywords(normalized, UPPER_KEYWORDS)

    # Disambiguate "t-shirt dress", "shirt dress", "maxi skirt"
    if "shirt dress" in normalized or "t-shirt dress" in normalized or "sweater dress" in normalized:
        dress_score += 4
    if "skirt" in normalized and "dress" not in normalized:
        lower_score += 3
    if "kurta set" in normalized or "co-ord" in normalized or "coord set" in normalized:
        dress_score += 3

    scores = {
        "dress": dress_score,
        "lower": lower_score,
        "upper": upper_score,
    }
    best_cat = max(scores, key=lambda k: scores[k])
    best_score = scores[best_cat]
    total = sum(scores.values())

    if best_score == 0:
        return fallback, 0.35

    confidence = min(0.98, 0.55 + (best_score / max(1, total)) * 0.43)
    return best_cat, round(confidence, 2)


def detect_fit(text: str) -> tuple[FitType, str]:
    normalized = re.sub(r"[_/|+]+", " ", text.lower())
    for fit_name, kws, rationale in FIT_RULES:
        for kw in kws:
            pattern = r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])"
            if re.search(pattern, normalized):
                return fit_name, f"Detected '{kw}' -> {rationale}"
    return "regular", "Standard classic fit preserving garment's natural cut"


def detect_photo_type(image_bytes: Optional[bytes]) -> PhotoType:
    """
    Heuristic image analyzer:
    E-commerce flat-lay / ghost-mannequin product shots typically have uniform
    clean white or studio-gray outer borders (>62% bright uniform border pixels),
    whereas on-model photos have varied backgrounds or wider tonal variance.
    """
    if not image_bytes:
        return "flat-lay"
    try:
        img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        img.thumbnail((160, 160))
        w, h = img.size
        pixels = img.load()

        border_pixels = []
        margin = max(2, min(w, h) // 16)
        for x in range(w):
            for y in range(margin):
                border_pixels.append(pixels[x, y])
                border_pixels.append(pixels[x, h - 1 - y])
        for y in range(h):
            for x in range(margin):
                border_pixels.append(pixels[x, y])
                border_pixels.append(pixels[w - 1 - x, y])

        if not border_pixels:
            return "flat-lay"

        clean_bg = sum(
            1 for r, g, b in border_pixels
            if r > 228 and g > 228 and b > 228 and max(r, g, b) - min(r, g, b) < 18
        )
        ratio = clean_bg / len(border_pixels)
        # Check center-top skin-like pixels as a quick model-head heuristic
        skin_hits = 0
        top_samples = 0
        for x in range(w // 3, (2 * w) // 3):
            for y in range(max(1, h // 20), max(2, h // 4)):
                r, g, b = pixels[x, y]
                top_samples += 1
                if r > 95 and g > 40 and b > 20 and r > g and r > b and abs(r - g) > 15 and (r - b) > 15:
                    skin_hits += 1
        skin_ratio = skin_hits / max(1, top_samples)

        if skin_ratio > 0.14:
            return "model"
        if ratio > 0.62:
            return "flat-lay"
        return "model"
    except Exception:
        return "flat-lay"


def build_garment_description(title: str, category: CategoryType, fit: FitType) -> str:
    clean_title = re.sub(r"\s+", " ", (title or "").strip())[:110]
    fit_phrase = {
        "skinny": "skinny tight body-hugging fit",
        "slim": "slim tailored fitted silhouette",
        "regular": "classic regular fit",
        "relaxed": "relaxed comfortable loose drape",
        "oversized": "oversized baggy loose-fitting silhouette",
    }[fit]
    cat_phrase = {
        "upper": "upper-body garment",
        "lower": "lower-body garment",
        "dress": "full-length outfit",
    }[category]
    if clean_title:
        return f"{fit_phrase} {cat_phrase}: {clean_title}"
    return f"{fit_phrase} {cat_phrase}"


def analyze_garment(
    title: str = "",
    url: str = "",
    description: str = "",
    image_bytes: Optional[bytes] = None,
    fallback_category: CategoryType = "upper",
    override_category: Optional[CategoryType] = None,
    override_fit: Optional[FitType] = None,
    override_photo_type: Optional[PhotoType] = None,
) -> GarmentAnalysis:
    combined_text = f"{title} {url} {description}".strip()
    detected_cat, conf = detect_category(combined_text, fallback=fallback_category)
    category = override_category or detected_cat

    detected_fit, fit_rationale = detect_fit(combined_text)
    if override_fit:
        fit = override_fit
        fit_rationale = f"User selected '{override_fit}' silhouette precision"
    else:
        fit = detected_fit

    photo_type = override_photo_type or detect_photo_type(image_bytes)

    # Brain parameter tuning:
    # - segmentation_free=True excels at preserving face, body & untouched clothing
    #   and naturally maps fitted/skinny/slim/regular cuts onto the user's real body.
    # - For explicitly oversized / wide-leg / flared garments, slightly lower
    #   segmentation_free or tuned guidance lets fabric drape naturally beyond tight sleeves/legs.
    if fit in ("oversized", "relaxed"):
        seg_free = False if category == "dress" else True
        guidance = 1.75
    elif fit in ("skinny", "slim"):
        seg_free = True
        guidance = 1.5
    else:
        seg_free = True
        guidance = 1.55

    garment_desc = build_garment_description(title, category, fit)
    return GarmentAnalysis(
        category=category,
        category_confidence=conf,
        fit=fit,
        fit_rationale=fit_rationale,
        photo_type=photo_type,
        garment_description=garment_desc,
        recommended_segmentation_free=seg_free,
        recommended_guidance_scale=guidance,
    )


def build_execution_plan(
    mode: Literal["upper", "lower", "combo", "dress"],
    upper_analysis: Optional[GarmentAnalysis] = None,
    lower_analysis: Optional[GarmentAnalysis] = None,
    dress_analysis: Optional[GarmentAnalysis] = None,
) -> dict:
    """
    Produces a human-readable + machine-executable try-on plan explaining
    exactly what changes and what stays untouched.
    """
    steps = []
    preserved = ["Face & facial features", "Skin tone & hair", "Body proportions & pose", "Background"]

    if mode == "upper" and upper_analysis:
        steps.append({
            "stage": 1,
            "target": "tops",
            "fit": upper_analysis.fit,
            "photo_type": upper_analysis.photo_type,
            "action": f"Swap upper wear ({upper_analysis.fit} fit)",
        })
        preserved.append("Your current lower wear (pants / jeans / skirt)")
    elif mode == "lower" and lower_analysis:
        steps.append({
            "stage": 1,
            "target": "bottoms",
            "fit": lower_analysis.fit,
            "photo_type": lower_analysis.photo_type,
            "action": f"Swap lower wear ({lower_analysis.fit} fit)",
        })
        preserved.append("Your current upper wear (shirt / top / jacket)")
    elif mode == "combo" and upper_analysis and lower_analysis:
        steps.append({
            "stage": 1,
            "target": "tops",
            "fit": upper_analysis.fit,
            "photo_type": upper_analysis.photo_type,
            "action": f"Stage 1: Apply upper wear ({upper_analysis.fit} fit) keeping lower base",
        })
        steps.append({
            "stage": 2,
            "target": "bottoms",
            "fit": lower_analysis.fit,
            "photo_type": lower_analysis.photo_type,
            "action": f"Stage 2: Apply lower wear ({lower_analysis.fit} fit) keeping new upper wear",
        })
    elif mode == "dress" and dress_analysis:
        steps.append({
            "stage": 1,
            "target": "one-pieces",
            "fit": dress_analysis.fit,
            "photo_type": dress_analysis.photo_type,
            "action": f"Apply full dress / one-piece ({dress_analysis.fit} fit)",
        })

    return {
        "mode": mode,
        "steps": steps,
        "preserved": preserved,
    }
