"""Enlaces para compartir fuera de la app: https://…/p/<id>.

Con la app instalada, Android la abre directo (assetlinks.json). Sin ella,
se ve una página con la publicación (solo si es pública) y la descarga.
"""

import uuid
from html import escape

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.models.publication import Publication
from app.services.publication_service import get_publication_by_id, is_private_profile

router = APIRouter(tags=["Links"], include_in_schema=False)

PACKAGE = "com.blueforest.connectdo"
# Huella pública de la firma de la app (android/firma.txt).
FINGERPRINT = (
    "86:F1:B3:47:C7:BC:C7:A0:50:D3:60:10:D6:F4:1E:5B:"
    "84:F8:A1:ED:07:D3:47:49:CB:04:CD:EF:07:88:18:0E"
)
DOWNLOAD = (
    "https://github.com/blueforestsv-crypto/connect-do-app/releases/latest/"
    "download/connect-do.apk"
)
MAX_TEXT = 300


@router.get("/.well-known/assetlinks.json")
async def asset_links() -> JSONResponse:
    return JSONResponse(
        [
            {
                "relation": ["delegate_permission/common.handle_all_urls"],
                "target": {
                    "namespace": "android_app",
                    "package_name": PACKAGE,
                    "sha256_cert_fingerprints": [FINGERPRINT],
                },
            }
        ]
    )


async def _public(
    session: AsyncSession, publication_id: uuid.UUID
) -> Publication | None:
    """La publicación, solo si cualquiera puede verla."""
    publication = await get_publication_by_id(session, publication_id)
    if (
        publication is None
        or not publication.is_active
        or publication.visibility != "public"
        or not publication.author.is_active
        or await is_private_profile(session, publication.author_id)
    ):
        return None
    return publication


def _image(publication: Publication) -> str | None:
    """Primera foto (o portada del video), en tamaño para vista previa."""
    for item in publication.media_items or []:
        url = item.get("url") or ""
        if not url.startswith("https://res.cloudinary.com/"):
            continue
        if item.get("type") == "video":
            url = url.rsplit(".", 1)[0] + ".jpg"
            return url.replace("/upload/", "/upload/so_0,c_limit,w_1000,q_auto/", 1)
        return url.replace("/upload/", "/upload/c_limit,w_1000,q_auto,f_jpg/", 1)
    return None


@router.get("/p/{publication_id}", response_class=HTMLResponse)
async def publication_page(
    publication_id: uuid.UUID, session: AsyncSession = Depends(get_db_session)
) -> HTMLResponse:
    publication = await _public(session, publication_id)
    shown = publication
    if publication is not None and publication.shared_id is not None:
        # De algo compartido se muestra la original.
        shown = await _public(session, publication.shared_id)

    if shown is None:
        title, text, image = "Publicación de Connect Do", "Ábrela en la app.", None
    else:
        author = f"{shown.author.first_name} {shown.author.last_name}".strip()
        title = f"{author} en Connect Do"
        text = shown.description.strip() or shown.title
        if len(text) > MAX_TEXT:
            text = text[:MAX_TEXT].rstrip() + "…"
        image = _image(shown)

    open_app = (
        f"intent://p/{publication_id}#Intent;scheme=connectdo;package={PACKAGE};end"
    )
    safe_title, safe_text = escape(title), escape(text)
    safe_image = escape(image) if image else ""
    og_image = f'<meta property="og:image" content="{safe_image}">' if image else ""
    picture = f'<img src="{safe_image}" alt="">' if image else ""
    return HTMLResponse(
        f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<meta property="og:site_name" content="Connect Do">
<meta property="og:type" content="article">
<meta property="og:title" content="{safe_title}">
<meta property="og:description" content="{safe_text}">
{og_image}
<title>{safe_title}</title>
<style>
  :root {{ --blue:#2563eb; --text:#0f172a; --muted:#475569; --bg:#f8fafc;
           --card:#ffffff; --border:#e2e8f0; }}
  @media (prefers-color-scheme: dark) {{
    :root {{ --text:#e2e8f0; --muted:#94a3b8; --bg:#0b1120; --card:#111827;
             --border:#1f2937; }}
  }}
  body {{ margin:0; font-family:system-ui,-apple-system,"Segoe UI",sans-serif;
          background:var(--bg); color:var(--text); line-height:1.5; }}
  main {{ max-width:520px; margin:0 auto; padding:24px 16px 48px; }}
  .brand {{ font-weight:800; font-size:20px; color:var(--blue); }}
  .card {{ background:var(--card); border:1px solid var(--border);
           border-radius:20px; overflow:hidden; margin:16px 0; }}
  .card div {{ padding:18px 20px; }}
  img {{ width:100%; display:block; max-height:60vh; object-fit:cover; }}
  h1 {{ font-size:18px; margin:0 0 8px; }}
  p {{ margin:0; white-space:pre-line; overflow-wrap:anywhere; }}
  a {{ display:block; text-align:center; padding:14px; border-radius:14px;
       font-weight:700; text-decoration:none; margin-top:10px; }}
  .open {{ background:var(--blue); color:#fff; }}
  .get {{ border:1px solid var(--border); color:var(--text); }}
</style>
</head>
<body><main>
<span class="brand">Connect Do</span>
<div class="card">{picture}<div><h1>{safe_title}</h1><p>{safe_text}</p></div></div>
<a class="open" href="{open_app}">Abrir en Connect Do</a>
<a class="get" href="{DOWNLOAD}">Descargar la app</a>
</main></body></html>""",
        status_code=200 if shown else 404,
        headers={
            "Content-Security-Policy": (
                "default-src 'none'; style-src 'unsafe-inline'; "
                "img-src https://res.cloudinary.com"
            )
        },
    )
