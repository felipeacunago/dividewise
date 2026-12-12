#!/usr/bin/env python3
"""Can a native app call the IAP-protected API with a Google ID token?

Signs in the way an installed app does (browser + PKCE, no client secret), then calls the API with
`Authorization: Bearer <ID token>`, refreshes the session and calls it again. Read-only: it only
sends GET requests to DivideWise, and changes nothing in Google Cloud. Tokens stay in memory and
are never printed.

    python3 scripts/iap_token_test.py CLIENT_ID

CLIENT_ID is an OAuth client of type iOS, the same one the app will use. Standard library only.
"""

import base64
import hashlib
import json
import re
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request

API = "https://dividewise-316948282598.us-central1.run.app"
# The web client IAP signs people in with. The token must be issued for it (its `aud`): IAP only
# accepts other clients' tokens in projects that belong to an organization, and this one does not.
IAP_CLIENT_ID = "316948282598-uv5unbh81ogi8qk25klgmc51v6qgeer1.apps.googleusercontent.com"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """IAP answers unauthenticated browsers with a redirect to the login page: report it as is."""

    def redirect_request(self, *args, **kwargs):
        return None


def sign_in(client_id: str) -> dict:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    # iOS clients return to the app through a URL scheme: the client ID reversed.
    scheme = ".".join(reversed(client_id.split(".")))
    redirect_uri = f"{scheme}:/oauth2redirect"
    url = AUTH_URL + "?" + urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
            "audience": IAP_CLIENT_ID,
        }
    )
    print(
        "1. Abre una pestaña nueva en Chrome y, antes de seguir, abre la consola (F12 > Console).\n"
        f"2. Pega esta URL en esa pestaña e inicia sesión:\n\n{url}\n\n"
        "3. Al final la página no avanza: es normal, este computador no tiene la app.\n"
        f"   En la consola aparece un mensaje con {scheme}:/oauth2redirect?...\n"
    )
    pasted = input("Copia ese mensaje completo y pégalo aquí: ")
    match = re.search(re.escape(redirect_uri) + r"\?([^\s'\"]+)", pasted)
    if not match:
        sys.exit("No encontré la URL de retorno en lo que pegaste.")
    result = dict(urllib.parse.parse_qsl(match.group(1)))
    if result.get("state") != state:
        sys.exit("Esa respuesta es de otro intento de login. Corre el script de nuevo.")
    if "code" not in result:
        sys.exit(f"No se completó el login: {result.get('error')}")
    return token_request(
        client_id,
        grant_type="authorization_code",
        code=result["code"],
        code_verifier=verifier,
        redirect_uri=redirect_uri,
        audience=IAP_CLIENT_ID,
    )


def token_request(client_id: str, **params: str) -> dict:
    data = urllib.parse.urlencode(params | {"client_id": client_id}).encode()
    try:
        with urllib.request.urlopen(TOKEN_URL, data, timeout=20) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        sys.exit(f"Google rechazó la solicitud de token ({exc.code}): {exc.read().decode()[:300]}")


def call(path: str, id_token: str | None) -> tuple[int, str]:
    headers = {"Authorization": f"Bearer {id_token}"} if id_token else {}
    request = urllib.request.Request(API + path, headers=headers)
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=30) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(errors="replace")


def check(label: str, id_token: str) -> bool:
    status, body = call("/api/me", id_token)
    try:
        ok = status == 200 and isinstance(json.loads(body), dict)
    except ValueError:
        ok = False
    print(f"{'OK   ' if ok else 'FALLA'} {label}: HTTP {status}" + ("" if ok else f" - {body[:200].strip()}"))
    return ok


def show_audience(id_token: str) -> None:
    payload = id_token.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    print(f"      Token para {'el cliente de IAP' if claims.get('aud') == IAP_CLIENT_ID else claims.get('aud')}")


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    client_id = sys.argv[1]
    if not client_id.endswith(".apps.googleusercontent.com"):
        sys.exit("El client ID debe terminar en .apps.googleusercontent.com")

    status, _ = call("/api/me", None)
    blocked = status in (302, 401, 403)
    print(f"{'OK   ' if blocked else 'FALLA'} Sin token, IAP bloquea: HTTP {status}")

    tokens = sign_in(client_id)
    show_audience(tokens["id_token"])
    first = check("Con ID token", tokens["id_token"])
    if "refresh_token" not in tokens:
        sys.exit("FALLA Google no entregó refresh token")
    renewed = token_request(client_id, grant_type="refresh_token", refresh_token=tokens["refresh_token"], audience=IAP_CLIENT_ID)
    if "id_token" not in renewed:
        sys.exit("FALLA La renovación no entregó un ID token nuevo")
    show_audience(renewed["id_token"])
    second = check("Con sesión renovada", renewed["id_token"])
    sys.exit(0 if blocked and first and second else 1)


if __name__ == "__main__":
    main()
