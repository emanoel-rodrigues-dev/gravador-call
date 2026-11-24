#!/usr/bin/env python3
"""
Gerador BYOK (Bring Your Own Key) de Avatar Animado (Calado + Falando) a partir de Foto Real.
Suporta Google Gemini (Nano Banana: gemini-2.5-flash-image) e OpenAI (gpt-image-1).
Opcional: o Gravador Call Studio funciona 100% grátis e offline sem nenhuma chave.
"""
import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Optional

ROOT_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT_DIR / ".env"


def load_env(path: Path = ENV_PATH):
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and v and k not in os.environ:
            os.environ[k] = v


def build_multipart(fields, files):
    boundary = f"----GravadorCallBoundary{uuid.uuid4().hex}"
    body = bytearray()
    for name, value in fields.items():
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        body.extend(str(value).encode("utf-8"))
        body.extend(b"\r\n")
    for field_name, filename, content_type, data in files:
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'.encode()
        )
        body.extend(f"Content-Type: {content_type}\r\n\r\n".encode())
        body.extend(data)
        body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())
    return boundary, bytes(body)


def call_gemini_edit(api_key: str, image_path: str, prompt: str, model: str = "gemini-2.5-flash-image"):
    with open(image_path, "rb") as f:
        img_b64 = base64.b64encode(f.read()).decode("ascii")

    ext = os.path.splitext(image_path)[1].lower()
    mime = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")

    payload = json.dumps(
        {
            "contents": [
                {
                    "parts": [
                        {"inline_data": {"mime_type": mime, "data": img_b64}},
                        {"text": prompt},
                    ]
                }
            ],
            "generationConfig": {
                "responseModalities": ["TEXT", "IMAGE"],
            },
        }
    ).encode("utf-8")

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    req = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            result = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Erro Gemini HTTP {e.code}: {err_body[:300]}") from e

    for cand in result.get("candidates", []):
        for part in cand.get("content", {}).get("parts", []):
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                out_mime = inline.get("mimeType") or inline.get("mime_type") or "image/png"
                return base64.b64decode(inline["data"]), out_mime

    raise RuntimeError(f"Gemini não retornou imagem: {json.dumps(result)[:300]}")


def call_openai_edit(api_key: str, image_path: str, prompt: str, model: str = "gpt-image-1", quality: str = "medium"):
    with open(image_path, "rb") as f:
        img_bytes = f.read()

    ext = os.path.splitext(image_path)[1].lower()
    mime = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
    filename = os.path.basename(image_path)

    fields = {"model": model, "prompt": prompt, "size": "1024x1024", "quality": quality}
    files = [("image[]", filename, mime, img_bytes)]
    boundary, payload = build_multipart(fields, files)

    req = urllib.request.Request(
        "https://api.openai.com/v1/images/edits",
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            result = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Erro OpenAI HTTP {e.code}: {err_body[:300]}") from e

    item = result["data"][0]
    if "b64_json" in item:
        return base64.b64decode(item["b64_json"]), "image/png"
    if "url" in item:
        with urllib.request.urlopen(item["url"], timeout=60) as r2:
            return r2.read(), "image/png"
    raise RuntimeError(f"Resposta inesperada da OpenAI: {str(result)[:300]}")


STYLE_PROMPTS = {
    "sticker": (
        "Transform the person in this photo into a sleek modern pop-art die-cut character sticker bust portrait (1:1 square) "
        "with a clean white sticker outline border, faithfully preserving their real facial identity, hair, glasses/accessories, and expression. "
        "Make it a flattering, natural front-facing eye-level bust portrait with balanced proportions (NO caricature distortion). "
        "Remove the photo background completely and place the sticker centered on a clean solid dark slate background (#0e161d). "
        "Expression: relaxed warm closed-mouth smile looking at camera (IDLE state). Crisp modern vector illustration linework, NO text."
    ),
    "ilustrado": (
        "Transform the person in this photo into a clean, modern stylized digital avatar bust portrait (1:1 square), "
        "faithfully preserving their real facial likeness, hair, and natural features. "
        "Make it a flattering front-facing eye-level portrait with clean soft studio lighting and zero background clutter. "
        "Solid dark slate background (#0e161d), calm friendly closed-mouth smile (IDLE state), high-craft profile illustration, NO text."
    ),
    "pixel": (
        "Transform the person in this photo into a crisp 32-bit hi-bit pixel art avatar bust portrait (1:1 square), "
        "faithfully preserving their real facial likeness and hairstyle. "
        "Front-facing bust centered on a solid dark console green-black background (#101a14), crisp pixel edges, "
        "calm friendly closed-mouth smile (IDLE state), NO text."
    ),
}

TALK_PROMPT = (
    "Edit this exact portrait to create the TALKING animation frame. "
    "CRITICAL LOCK: Keep the exact same framing, head position, face shape, hair, eyes, eyebrows, clothing, lighting, art style, and solid dark background 100% identical pixel-for-pixel. "
    "ONLY change the mouth: open their mouth naturally mid-sentence in a friendly speaking expression."
)


def generate_avatar_pair(
    photo_path: Path,
    out_dir: Path,
    style: str = "sticker",
    provider: str = "auto",
    gemini_key: str = "",
    openai_key: str = "",
) -> dict:
    """Gera `idle` + `wide` (falando) alinhados pixel-a-pixel na pasta do contato."""
    if style not in STYLE_PROMPTS:
        style = "sticker"

    chosen = provider
    if chosen == "auto":
        if gemini_key:
            chosen = "gemini"
        elif openai_key:
            chosen = "openai"
        else:
            raise RuntimeError(
                "Nenhuma chave BYOK configurada. Adicione sua GEMINI_API_KEY ou OPENAI_API_KEY em Contatos & Configs."
            )

    out_dir.mkdir(parents=True, exist_ok=True)
    for slot in ("idle", "wide"):
        for old in out_dir.glob(f"{slot}.*"):
            old.unlink(missing_ok=True)

    if chosen == "gemini":
        if not gemini_key:
            raise RuntimeError("GEMINI_API_KEY não configurada no .env local.")
        idle_bytes, mime1 = call_gemini_edit(gemini_key, str(photo_path), STYLE_PROMPTS[style])
        ext1 = ".jpg" if "jpeg" in mime1 else ".png"
        idle_path = out_dir / f"idle{ext1}"
        idle_path.write_bytes(idle_bytes)

        talk_bytes, mime2 = call_gemini_edit(gemini_key, str(idle_path), TALK_PROMPT)
        ext2 = ".jpg" if "jpeg" in mime2 else ".png"
        wide_path = out_dir / f"wide{ext2}"
        wide_path.write_bytes(talk_bytes)
    else:
        if not openai_key:
            raise RuntimeError("OPENAI_API_KEY não configurada no .env local.")
        idle_bytes, _ = call_openai_edit(openai_key, str(photo_path), STYLE_PROMPTS[style])
        idle_path = out_dir / "idle.png"
        idle_path.write_bytes(idle_bytes)

        talk_bytes, _ = call_openai_edit(openai_key, str(idle_path), TALK_PROMPT)
        wide_path = out_dir / "wide.png"
        wide_path.write_bytes(talk_bytes)

    return {"provider": chosen, "style": style, "idle": idle_path.name, "wide": wide_path.name}


def main():
    load_env(ENV_PATH)
    parser = argparse.ArgumentParser(description="Gera avatar animado (calado + falando) via Gemini ou OpenAI (BYOK).")
    parser.add_argument("--provider", choices=["auto", "gemini", "openai"], default="auto")
    parser.add_argument("--foto", required=True, help="Caminho da foto de referência")
    parser.add_argument("--estilo", choices=list(STYLE_PROMPTS.keys()), default="sticker")
    parser.add_argument("--out-dir", required=True, help="Pasta de destino (ex: vozes/avatars/meu_contato)")
    args = parser.parse_args()

    res = generate_avatar_pair(
        photo_path=Path(args.foto),
        out_dir=Path(args.out_dir),
        style=args.estilo,
        provider=args.provider,
        gemini_key=os.environ.get("GEMINI_API_KEY", "").strip(),
        openai_key=os.environ.get("OPENAI_API_KEY", "").strip(),
    )
    print(json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()
