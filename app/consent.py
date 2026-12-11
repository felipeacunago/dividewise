"""OAuth consent screen (Spanish), served by the web service behind IAP.

IAP already identified the person, so there is no login here: we show who is asking for access
and, on "Permitir", hand a one-time code back to the MCP client.
CSRF protection: a per-request random token bound to the IAP user, plus an Origin check.
"""

from html import escape
from urllib.parse import urlparse

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from . import auth, oauth
from .service import ServiceError

router = APIRouter()

PAGE = """<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Autorizar acceso · DivideWise</title>
<link rel="stylesheet" href="/static/styles.css">
<style>.consent{{max-width:460px;margin:3rem auto}} .consent ul{{padding-left:1.2rem}} .consent li{{margin:.3rem 0}}
.consent .actions{{display:flex;gap:.5rem;margin-top:1.25rem}} .consent .actions button{{flex:1}}</style>
</head><body><main class="consent"><div class="card">
<div class="row" style="margin-bottom:1rem"><span class="logo" style="width:40px;height:40px;font-size:1.4rem;border-radius:12px;display:inline-grid;place-items:center;background:var(--brand);color:#fff">÷</span>
<b style="font-size:1.2rem">DivideWise</b></div>
{body}
</div></main></body></html>"""


def _page(body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(PAGE.format(body=body), status_code=status, headers={"Cache-Control": "no-store"})


def _error(message: str, status: int = 400) -> HTMLResponse:
    return _page(
        f"<h2>No se pudo completar la autorización</h2><p>{escape(message)}</p>"
        "<p class='muted small'>Vuelve a la aplicación y empieza la conexión de nuevo.</p>",
        status,
    )


ERRORS = {
    "Authorization request not found or expired": "La solicitud no existe o expiró (duran 10 minutos).",
    "Authorization request belongs to another user": "Esta solicitud fue abierta por otra cuenta.",
    "Authorization request not found, expired or already answered": "La solicitud expiró o ya fue respondida.",
    "Unknown client": "La aplicación que pidió acceso no está registrada.",
}


@router.get("/oauth/consent", include_in_schema=False)
async def consent_page(request: Request, request_id: str = Query("", alias="request")) -> HTMLResponse:
    try:
        user = await auth.user_from_iap(request.headers)
        row, client_info = await oauth.load_consent_request(request_id, user)
    except auth.AuthError:
        return _error("No pudimos identificar tu cuenta de Google.", 401)
    except ServiceError as exc:
        return _error(ERRORS.get(exc.message, exc.message))
    client = oauth.client_display(client_info)
    hosts = ", ".join(client["redirect_hosts"]) or "la aplicación"
    body = f"""
<h2>{escape(client["name"])} quiere acceder a tu cuenta</h2>
<p class="muted">Conectado como <b>{escape(user.email or "")}</b></p>
<p>Si lo permites, podrá:</p>
<ul>
  <li>Ver tus grupos, miembros, gastos y saldos</li>
  <li>Agregar, editar y eliminar gastos y pagos</li>
  <li>Crear grupos y agregar personas</li>
</ul>
<p class="small muted">La conexión se renueva sola mientras la uses; si pasa 30 días sin usarse, expira.
Puedes desconectarla cuando quieras en <b>Ajustes</b>. Al terminar volverás a <b>{escape(hosts)}</b>.</p>
<form method="post" action="/oauth/consent">
  <input type="hidden" name="request_id" value="{escape(request_id)}">
  <input type="hidden" name="csrf" value="{escape(row["csrf"])}">
  <div class="actions">
    <button type="submit" name="decision" value="deny" class="secondary">Cancelar</button>
    <button type="submit" name="decision" value="allow">Permitir</button>
  </div>
</form>"""
    return _page(body)


@router.post("/oauth/consent", include_in_schema=False)
async def consent_decision(
    request: Request,
    request_id: str = Form(...),
    csrf: str = Form(...),
    decision: str = Form(...),
):
    origin = request.headers.get("origin")
    if origin and urlparse(origin).netloc != request.headers.get("host"):
        return _error("Origen de la solicitud no válido.", 403)
    try:
        user = await auth.user_from_iap(request.headers)
        target = await oauth.decide_consent(request_id, csrf, decision == "allow", user)
    except auth.AuthError:
        return _error("No pudimos identificar tu cuenta de Google.", 401)
    except ServiceError as exc:
        return _error(ERRORS.get(exc.message, exc.message))
    return RedirectResponse(target, status_code=303)
