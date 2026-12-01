"""Image generation through the LLM gateway's OpenAI-compatible /images/generations (IMAGE_MODEL_ID).

Generated images illustrate; they never carry data. Charts, KPI tiles and infographics are drawn from the data by
the renderers, because image models invent and misspell numbers and labels."""

from __future__ import annotations

import base64
from dataclasses import dataclass

import httpx

from retail_insights_copilot.config import settings

SIZES = {"square": "1024x1024", "landscape": "1536x1024", "portrait": "1024x1536"}


class ImageError(RuntimeError):
    pass


@dataclass
class GeneratedImage:
    png: bytes
    model: str
    size: str
    cost_usd: float
    revised_prompt: str = ""


async def generate(prompt: str, aspect: str = "square") -> GeneratedImage:
    s = settings()
    if not s.image_model:
        raise ImageError("Image generation is turned off (IMAGE_MODEL_ID is empty).")
    if not s.llm_api_key:
        raise ImageError("No LLM gateway key is configured.")
    size = SIZES.get(aspect, SIZES["square"])
    async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=10)) as h:
        r = await h.post(f"{s.llm_base_url.rstrip('/')}/images/generations",
                         headers={"Authorization": f"Bearer {s.llm_api_key}"},
                         json={"model": s.image_model, "prompt": prompt, "size": size, "n": 1})
    if r.status_code >= 400:
        try:
            detail = r.json().get("error", {}).get("message") or r.text
        except ValueError:
            detail = r.text
        raise ImageError(f"Image generation failed ({r.status_code}): {str(detail)[:300]}")
    body = r.json()
    item = (body.get("data") or [{}])[0]
    if item.get("b64_json"):
        png = base64.b64decode(item["b64_json"])
    elif item.get("url"):
        async with httpx.AsyncClient(timeout=60) as h:
            png = (await h.get(item["url"])).content
    else:
        raise ImageError("The image model returned no image.")
    cost = (body.get("usage") or {}).get("cost")
    return GeneratedImage(png=png, model=s.image_model, size=size,
                          cost_usd=float(cost) if isinstance(cost, (int, float)) else s.image_price_usd,
                          revised_prompt=str(item.get("revised_prompt") or ""))
