"""
FastAPI Backend for Try On — Intelligent Virtual Fitting Room.
"""

from __future__ import annotations

import asyncio
import base64
import os
from pathlib import Path
from typing import Literal, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.brain import (
    CategoryType,
    FitType,
    PhotoType,
    analyze_garment,
    build_execution_plan,
    detect_photo_type,
)
from backend.scraper import extract_product_from_url, fetch_image_bytes
from backend.vton_engines import EngineName, run_single_tryon

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"

app = FastAPI(title="Try On API", version="1.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")
    icons_dir = FRONTEND_DIR / "icons"
    if icons_dir.exists():
        app.mount("/icons", StaticFiles(directory=str(icons_dir)), name="icons")


class ExtractRequest(BaseModel):
    url: str
    expected_slot: Optional[CategoryType] = None
    override_fit: Optional[FitType] = None


def _to_data_url(raw_bytes: bytes, mime: str = "image/jpeg") -> str:
    b64 = base64.b64encode(raw_bytes).decode("ascii")
    return f"data:{mime};base64,{b64}"


@app.get("/")
async def serve_index():
    index_path = FRONTEND_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend not found")
    return FileResponse(str(index_path))


@app.get("/{asset_name}")
async def serve_root_asset(asset_name: str):
    if asset_name in ("styles.css", "app.js", "manifest.webmanifest", "sw.js"):
        p = FRONTEND_DIR / asset_name
        if p.exists():
            return FileResponse(str(p))
    raise HTTPException(status_code=404, detail="Not found")


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "app": "Try On",
        "engines": [
            {"id": "auto", "name": "Auto Smart Chain (Free)", "recommended": True},
            {"id": "fashn", "name": "FASHN VTON v1.5 (Free ZeroGPU)", "supports": ["upper", "lower", "dress"]},
            {"id": "ootd", "name": "OOTDiffusion DC (Free ZeroGPU)", "supports": ["upper", "lower", "dress"]},
            {"id": "idm", "name": "IDM-VTON (Free ZeroGPU)", "supports": ["upper", "dress"]},
            {"id": "kling", "name": "Kling Kolors API (Paid BYOK)", "supports": ["upper", "lower", "dress"]},
        ],
    }


@app.post("/api/extract-product")
async def api_extract_product(req: ExtractRequest):
    if not req.url or not req.url.strip():
        raise HTTPException(status_code=400, detail="Please paste a valid product link.")

    product = await extract_product_from_url(req.url)
    candidate_urls = product.image_urls[:8] if product.image_urls else ([product.image_url] if product.image_url else [])

    gallery_items: list[dict] = []
    first_bytes: Optional[bytes] = None

    if candidate_urls:
        fetched = await asyncio.gather(
            *(fetch_image_bytes(u, referer=product.resolved_url) for u in candidate_urls),
            return_exceptions=True,
        )
        for idx, res in enumerate(fetched):
            if isinstance(res, Exception) or not res or not res[0]:
                continue
            raw_bytes, mime = res
            if first_bytes is None:
                first_bytes = raw_bytes
            ptype = detect_photo_type(raw_bytes)
            gallery_items.append({
                "index": len(gallery_items),
                "url": candidate_urls[idx],
                "data_url": _to_data_url(raw_bytes, mime or "image/jpeg"),
                "photo_type": ptype,
            })

    fallback_cat: CategoryType = req.expected_slot or "upper"
    analysis = analyze_garment(
        title=product.title,
        url=product.resolved_url,
        description=product.description,
        image_bytes=first_bytes,
        fallback_category=fallback_cat,
        override_fit=req.override_fit,
    )

    slot_mismatch = bool(
        req.expected_slot
        and analysis.category != req.expected_slot
        and analysis.category_confidence >= 0.7
    )

    return {
        "product": product.to_dict(),
        "image_data_url": gallery_items[0]["data_url"] if gallery_items else None,
        "gallery": gallery_items,
        "analysis": analysis.to_dict(),
        "slot_mismatch": slot_mismatch,
        "suggested_slot": analysis.category,
    }


@app.post("/api/analyze-garment")
async def api_analyze_garment(
    image: UploadFile = File(...),
    title: str = Form(""),
    expected_slot: Optional[CategoryType] = Form(None),
    override_fit: Optional[FitType] = Form(None),
):
    raw = await image.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty garment image.")

    analysis = analyze_garment(
        title=title or (image.filename or ""),
        image_bytes=raw,
        fallback_category=expected_slot or "upper",
        override_fit=override_fit,
    )
    mime = image.content_type or "image/jpeg"
    data_url = _to_data_url(raw, mime)
    return {
        "image_data_url": data_url,
        "gallery": [{"index": 0, "url": "", "data_url": data_url, "photo_type": analysis.photo_type}],
        "analysis": analysis.to_dict(),
    }


async def _resolve_garment_bytes(
    upload: Optional[UploadFile],
    image_url: Optional[str],
    referer: Optional[str],
    label: str,
) -> bytes:
    if upload is not None:
        raw = await upload.read()
        if raw:
            return raw
    if image_url:
        if image_url.startswith("data:"):
            try:
                _, b64_part = image_url.split(",", 1)
                return base64.b64decode(b64_part)
            except Exception:
                pass
        fetched, _ = await fetch_image_bytes(image_url, referer=referer)
        if fetched:
            return fetched
    raise HTTPException(
        status_code=400,
        detail=f"Missing or unreadable {label} garment image. Paste a product link or upload the cloth image.",
    )


@app.post("/api/try-on")
async def api_try_on(
    person_image: UploadFile = File(...),
    mode: Literal["upper", "lower", "combo", "dress"] = Form(...),
    engine: EngineName = Form("auto"),
    seed: int = Form(42),
    hf_token: Optional[str] = Form(None),
    kling_key: Optional[str] = Form(None),
    # Upper garment inputs
    upper_image: Optional[UploadFile] = File(None),
    upper_image_url: Optional[str] = Form(None),
    upper_source_url: Optional[str] = Form(None),
    upper_title: str = Form(""),
    upper_fit: Optional[FitType] = Form(None),
    upper_photo_type: Optional[PhotoType] = Form(None),
    # Lower garment inputs
    lower_image: Optional[UploadFile] = File(None),
    lower_image_url: Optional[str] = Form(None),
    lower_source_url: Optional[str] = Form(None),
    lower_title: str = Form(""),
    lower_fit: Optional[FitType] = Form(None),
    lower_photo_type: Optional[PhotoType] = Form(None),
    # Dress / one-piece inputs
    dress_image: Optional[UploadFile] = File(None),
    dress_image_url: Optional[str] = Form(None),
    dress_source_url: Optional[str] = Form(None),
    dress_title: str = Form(""),
    dress_fit: Optional[FitType] = Form(None),
    dress_photo_type: Optional[PhotoType] = Form(None),
):
    person_bytes = await person_image.read()
    if not person_bytes:
        raise HTTPException(status_code=400, detail="Please upload your photo first.")

    effective_hf = (hf_token or os.environ.get("HF_TOKEN") or "").strip() or None
    effective_kling = (kling_key or os.environ.get("KLING_API_KEY") or "").strip() or None

    engines_used: list[str] = []
    total_elapsed = 0.0
    intermediate_data_url: Optional[str] = None

    try:
        if mode == "upper":
            g_bytes = await _resolve_garment_bytes(upper_image, upper_image_url, upper_source_url, "upper")
            analysis = analyze_garment(
                title=upper_title,
                url=upper_source_url or "",
                image_bytes=g_bytes,
                fallback_category="upper",
                override_category="upper",
                override_fit=upper_fit,
                override_photo_type=upper_photo_type,
            )
            plan = build_execution_plan("upper", upper_analysis=analysis)
            res = await run_single_tryon(
                person_bytes, g_bytes, analysis, engine=engine, seed=seed,
                hf_token=effective_hf, kling_key=effective_kling,
            )
            final_bytes = res.image_bytes
            engines_used.append(res.engine_used)
            total_elapsed = res.elapsed_sec

        elif mode == "lower":
            g_bytes = await _resolve_garment_bytes(lower_image, lower_image_url, lower_source_url, "lower")
            analysis = analyze_garment(
                title=lower_title,
                url=lower_source_url or "",
                image_bytes=g_bytes,
                fallback_category="lower",
                override_category="lower",
                override_fit=lower_fit,
                override_photo_type=lower_photo_type,
            )
            plan = build_execution_plan("lower", lower_analysis=analysis)
            res = await run_single_tryon(
                person_bytes, g_bytes, analysis, engine=engine, seed=seed,
                hf_token=effective_hf, kling_key=effective_kling,
            )
            final_bytes = res.image_bytes
            engines_used.append(res.engine_used)
            total_elapsed = res.elapsed_sec

        elif mode == "dress":
            g_bytes = await _resolve_garment_bytes(dress_image, dress_image_url, dress_source_url, "dress")
            analysis = analyze_garment(
                title=dress_title,
                url=dress_source_url or "",
                image_bytes=g_bytes,
                fallback_category="dress",
                override_category="dress",
                override_fit=dress_fit,
                override_photo_type=dress_photo_type,
            )
            plan = build_execution_plan("dress", dress_analysis=analysis)
            res = await run_single_tryon(
                person_bytes, g_bytes, analysis, engine=engine, seed=seed,
                hf_token=effective_hf, kling_key=effective_kling,
            )
            final_bytes = res.image_bytes
            engines_used.append(res.engine_used)
            total_elapsed = res.elapsed_sec

        elif mode == "combo":
            u_bytes = await _resolve_garment_bytes(upper_image, upper_image_url, upper_source_url, "upper")
            l_bytes = await _resolve_garment_bytes(lower_image, lower_image_url, lower_source_url, "lower")

            u_analysis = analyze_garment(
                title=upper_title,
                url=upper_source_url or "",
                image_bytes=u_bytes,
                fallback_category="upper",
                override_category="upper",
                override_fit=upper_fit,
                override_photo_type=upper_photo_type,
            )
            l_analysis = analyze_garment(
                title=lower_title,
                url=lower_source_url or "",
                image_bytes=l_bytes,
                fallback_category="lower",
                override_category="lower",
                override_fit=lower_fit,
                override_photo_type=lower_photo_type,
            )
            plan = build_execution_plan("combo", upper_analysis=u_analysis, lower_analysis=l_analysis)

            stage1 = await run_single_tryon(
                person_bytes, u_bytes, u_analysis, engine=engine, seed=seed,
                hf_token=effective_hf, kling_key=effective_kling,
            )
            intermediate_data_url = _to_data_url(stage1.image_bytes, "image/png")

            stage2 = await run_single_tryon(
                stage1.image_bytes, l_bytes, l_analysis, engine=engine, seed=seed + 1,
                hf_token=effective_hf, kling_key=effective_kling,
            )
            final_bytes = stage2.image_bytes
            engines_used.extend([stage1.engine_used, stage2.engine_used])
            total_elapsed = round(stage1.elapsed_sec + stage2.elapsed_sec, 2)
        else:
            raise HTTPException(status_code=400, detail="Invalid mode.")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    return {
        "result_image": _to_data_url(final_bytes, "image/png"),
        "intermediate_image": intermediate_data_url,
        "plan": plan,
        "engines_used": engines_used,
        "elapsed_sec": total_elapsed,
    }
