"""
Multi-Engine Virtual Try-On Orchestrator for Try On.
Supports:
- FASHN VTON v1.5 (Free ZeroGPU via Hugging Face Space `fashn-ai/fashn-vton-1.5`)
- OOTDiffusion (Free ZeroGPU via `levihsu/OOTDiffusion` /process_dc)
- IDM-VTON (Free ZeroGPU via `yisol/IDM-VTON` for tops/dresses)
- Kling Kolors Virtual Try-On API (Paid BYOK optional engine)
"""

from __future__ import annotations

import asyncio
import base64
import io
import os
import tempfile
import time
from dataclasses import dataclass
from typing import Literal, Optional

import httpx
import jwt
from gradio_client import Client, handle_file
from PIL import Image, ImageOps

from backend.brain import GarmentAnalysis

EngineName = Literal["auto", "fashn", "ootd", "idm", "kling"]


@dataclass
class EngineResult:
    image_bytes: bytes
    engine_used: str
    elapsed_sec: float


def normalize_image_to_file(raw_bytes: bytes, suffix: str = ".jpg", max_dim: int = 1280) -> str:
    """
    Converts any uploaded/scraped image (PNG with alpha, WebP, EXIF-rotated JPEG)
    into a clean RGB JPEG temp file with EXIF orientation applied and safe max size.
    """
    with Image.open(io.BytesIO(raw_bytes)) as opened:
        img = ImageOps.exif_transpose(opened)
        if img.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            rgba = img.convert("RGBA")
            bg.paste(rgba, mask=rgba.split()[-1])
            img = bg
        elif img.mode != "RGB":
            img = img.convert("RGB")

        w, h = img.size
        if max(w, h) > max_dim:
            scale = max_dim / max(w, h)
            img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)

        fd, path = tempfile.mkstemp(suffix=suffix)
        os.close(fd)
        img.save(path, format="JPEG", quality=92)
    return path


def _extract_gradio_image_bytes(result) -> bytes:
    """Resolves Gradio predict output (str filepath, dict with path/url, or list/tuple)."""
    candidate = result
    if isinstance(candidate, (list, tuple)) and candidate:
        candidate = candidate[0]
    if isinstance(candidate, dict):
        if "image" in candidate:
            candidate = candidate["image"]
        if isinstance(candidate, dict):
            path = candidate.get("path")
            url = candidate.get("url")
            if path and os.path.exists(path):
                with open(path, "rb") as f:
                    return f.read()
            if url:
                r = httpx.get(url, timeout=30.0)
                r.raise_for_status()
                return r.content
    if isinstance(candidate, str) and os.path.exists(candidate):
        with open(candidate, "rb") as f:
            return f.read()
    raise RuntimeError(f"Unexpected Gradio output structure: {type(result)}")


def _run_fashn_sync(
    person_path: str,
    garment_path: str,
    analysis: GarmentAnalysis,
    seed: int,
    hf_token: Optional[str],
) -> bytes:
    cat_map = {
        "upper": "tops",
        "lower": "bottoms",
        "dress": "one-pieces",
    }
    client = Client("fashn-ai/fashn-vton-1.5", token=hf_token or None, verbose=False)
    result = client.predict(
        person_image=handle_file(person_path),
        garment_image=handle_file(garment_path),
        category=cat_map[analysis.category],
        garment_photo_type=analysis.photo_type,
        num_timesteps=40,
        guidance_scale=analysis.recommended_guidance_scale,
        seed=seed,
        segmentation_free=analysis.recommended_segmentation_free,
        api_name="/try_on",
    )
    return _extract_gradio_image_bytes(result)


def _run_ootd_sync(
    person_path: str,
    garment_path: str,
    analysis: GarmentAnalysis,
    seed: int,
    hf_token: Optional[str],
) -> bytes:
    cat_map = {
        "upper": "Upper-body",
        "lower": "Lower-body",
        "dress": "Dress",
    }
    client = Client("levihsu/OOTDiffusion", token=hf_token or None, verbose=False)
    result = client.predict(
        vton_img=handle_file(person_path),
        garm_img=handle_file(garment_path),
        category=cat_map[analysis.category],
        n_samples=1,
        n_steps=20,
        image_scale=2.0,
        seed=seed if seed >= 0 else -1,
        api_name="/process_dc",
    )
    return _extract_gradio_image_bytes(result)


def _run_idm_sync(
    person_path: str,
    garment_path: str,
    analysis: GarmentAnalysis,
    seed: int,
    hf_token: Optional[str],
) -> bytes:
    if analysis.category == "lower":
        raise RuntimeError("IDM-VTON auto-masking targets upper/dress garments; use FASHN or OOTDiffusion for bottoms.")
    client = Client("yisol/IDM-VTON", token=hf_token or None, verbose=False)
    result = client.predict(
        dict={"background": handle_file(person_path), "layers": [], "composite": None},
        garm_img=handle_file(garment_path),
        garment_des=analysis.garment_description,
        is_checked=True,
        is_checked_crop=False,
        denoise_steps=30,
        seed=seed,
        api_name="/tryon",
    )
    return _extract_gradio_image_bytes(result)


def _make_kling_auth_header(kling_key: str) -> str:
    key = kling_key.strip()
    if ":" in key and not key.startswith("http"):
        ak, sk = key.split(":", 1)
        now = int(time.time())
        payload = {"iss": ak.strip(), "exp": now + 1800, "nbf": now - 5}
        token = jwt.encode(payload, sk.strip(), algorithm="HS256", headers={"alg": "HS256", "typ": "JWT"})
        return f"Bearer {token}"
    if key.lower().startswith("bearer "):
        return key
    return f"Bearer {key}"


async def _run_kling_async(
    person_bytes: bytes,
    garment_bytes: bytes,
    kling_key: str,
) -> bytes:
    if not kling_key or not kling_key.strip():
        raise RuntimeError("No Kling API key provided.")

    auth_header = _make_kling_auth_header(kling_key)
    headers = {
        "Authorization": auth_header,
        "Content-Type": "application/json",
    }
    payload = {
        "model_name": "kolors-virtual-try-on-v1-5",
        "human_image": base64.b64encode(person_bytes).decode("ascii"),
        "cloth_image": base64.b64encode(garment_bytes).decode("ascii"),
    }

    endpoints = [
        "https://api.klingai.com/v1/images/kolors-virtual-try-on",
        "https://api.klingai.com/kling/v1/images/kolors-virtual-try-on",
    ]

    async with httpx.AsyncClient(timeout=45.0) as client:
        submit_data = None
        last_err = ""
        used_base = endpoints[0]
        for ep in endpoints:
            resp = await client.post(ep, headers=headers, json=payload)
            if resp.status_code == 404:
                continue
            try:
                body = resp.json()
            except Exception:
                body = {"raw": resp.text[:300]}
            if resp.status_code == 200 and body.get("code") in (0, None) and body.get("data", {}).get("task_id"):
                submit_data = body["data"]
                used_base = ep
                break
            last_err = f"HTTP {resp.status_code}: {body.get('message') or body}"
            if resp.status_code in (401, 403):
                raise RuntimeError(
                    f"Kling API rejected credentials ({last_err}). "
                    "Kling Developer API requires prepaid API resource packs separate from web credits. "
                    "Switch Engine to 'Auto (Free ZeroGPU)' to run free!"
                )

        if not submit_data:
            raise RuntimeError(f"Kling API failed: {last_err or 'Endpoint unreachable'}")

        task_id = submit_data["task_id"]
        status_url = f"{used_base}/{task_id}"

        for _ in range(45):
            await asyncio.sleep(2.5)
            poll = await client.get(status_url, headers=headers)
            pbody = poll.json() if poll.headers.get("content-type", "").startswith("application/json") else {}
            pdata = pbody.get("data") or {}
            status = pdata.get("task_status") or pdata.get("status")
            if status in ("succeed", "succeeded", "completed"):
                imgs = pdata.get("task_result", {}).get("images") or pdata.get("images") or []
                if imgs:
                    img_url = imgs[0].get("url") if isinstance(imgs[0], dict) else imgs[0]
                    dl = await client.get(img_url, timeout=30.0)
                    dl.raise_for_status()
                    return dl.content
                raise RuntimeError("Kling succeeded but returned no image URL.")
            if status in ("failed", "error"):
                raise RuntimeError(f"Kling task failed: {pdata.get('task_status_msg') or pbody}")

        raise RuntimeError("Kling API timed out waiting for generation.")


async def run_single_tryon(
    person_bytes: bytes,
    garment_bytes: bytes,
    analysis: GarmentAnalysis,
    engine: EngineName = "auto",
    seed: int = 42,
    hf_token: Optional[str] = None,
    kling_key: Optional[str] = None,
) -> EngineResult:
    start = time.perf_counter()
    person_path = normalize_image_to_file(person_bytes, ".jpg")
    garment_path = normalize_image_to_file(garment_bytes, ".jpg")

    try:
        if engine == "kling":
            with open(person_path, "rb") as pf, open(garment_path, "rb") as gf:
                p_norm, g_norm = pf.read(), gf.read()
            out_bytes = await _run_kling_async(p_norm, g_norm, kling_key or "")
            return EngineResult(out_bytes, "Kling Kolors Virtual Try-On", round(time.perf_counter() - start, 2))

        if engine == "fashn":
            candidates = [("FASHN VTON v1.5", _run_fashn_sync)]
        elif engine == "ootd":
            candidates = [("OOTDiffusion", _run_ootd_sync)]
        elif engine == "idm":
            candidates = [("IDM-VTON", _run_idm_sync)]
        else:
            # Auto free ZeroGPU chain: FASHN first (supports tops/bottoms/one-pieces & flat-lay/model),
            # then OOTDiffusion (supports upper/lower/dress), then IDM-VTON (tops/dress)
            candidates = [
                ("FASHN VTON v1.5", _run_fashn_sync),
                ("OOTDiffusion", _run_ootd_sync),
            ]
            if analysis.category != "lower":
                candidates.append(("IDM-VTON", _run_idm_sync))

        errors = []
        for label, fn in candidates:
            try:
                out_bytes = await asyncio.to_thread(
                    fn, person_path, garment_path, analysis, seed, hf_token
                )
                return EngineResult(out_bytes, label, round(time.perf_counter() - start, 2))
            except Exception as exc:
                errors.append(f"{label}: {exc}")
                continue

        raise RuntimeError(
            "All selected try-on engines are busy or hit free ZeroGPU queue limits. "
            "Tip: You can retry in a moment or add a free Hugging Face token in Engine Settings.\nDetails: "
            + " | ".join(errors)
        )
    finally:
        for p in (person_path, garment_path):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass
