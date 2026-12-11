"""Who is using the portal. The portal keeps no accounts or passwords.

AUTH_MODE (environment):
  okta   Okta sign-in (OpenID Connect, authorization code). Normal use.
         OKTA_ISSUER, OKTA_CLIENT_ID, OKTA_CLIENT_SECRET (Secret Manager → env), PORTAL_BASE_URL
  fixed  No sign-in screen: every visitor is PORTAL_FIXED_USER (operator). Only for the
         period before the Okta app is registered, and only while the ALB route and the
         firewall let nothing but the operators' address range reach the portal.
  dev    Local run on a PC: type any e-mail. Refused on Cloud Run.

Role: `admin` when the e-mail is in config `admin_emails` (or PORTAL_ADMINS, comma separated),
otherwise `member` (sees only tasks whose identity.members include the e-mail).

The ID token is taken straight from Okta's token endpoint over TLS (code flow with a
client secret), which OpenID Connect allows in place of checking its signature
(Core 1.0, 3.1.3.7); issuer, audience, expiry and nonce are still checked.
"""
import base64
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

import gcp


class AuthError(RuntimeError):
    pass


def mode() -> str:
    value = os.environ.get("AUTH_MODE", "okta").strip().lower()
    if value not in ("okta", "fixed", "dev"):
        raise AuthError(f"AUTH_MODE must be okta, fixed or dev (got {value!r})")
    if value == "dev" and gcp.on_cloud_run():
        raise AuthError("AUTH_MODE=dev is for a local run only")
    if value == "fixed" and not os.environ.get("PORTAL_FIXED_USER"):
        raise AuthError("AUTH_MODE=fixed needs PORTAL_FIXED_USER")
    return value


def admins(config: dict) -> set[str]:
    listed = list(config.get("admin_emails", [])) + os.environ.get("PORTAL_ADMINS", "").split(",")
    return {item.strip().lower() for item in listed if item.strip()}


def role_of(email: str, config: dict) -> str:
    return "admin" if email.lower() in admins(config) else "member"


def fixed_user() -> str:
    return os.environ.get("PORTAL_FIXED_USER", "").strip().lower()


def allowed_email(email: str, config: dict) -> bool:
    domains = [item.lower() for item in config.get("login_domains") or config.get("member_domains", [])]
    return bool(email) and (not domains or email.rsplit("@", 1)[-1].lower() in domains)


# ---------------------------------------------------------------------- Okta
_DISCOVERY: dict = {}


def _okta() -> dict:
    values = {key: os.environ.get(key, "") for key in ("OKTA_ISSUER", "OKTA_CLIENT_ID", "OKTA_CLIENT_SECRET",
                                                      "PORTAL_BASE_URL")}
    missing = [key for key, value in values.items() if not value]
    if missing:
        raise AuthError("Okta setting missing: " + ", ".join(missing))
    values["OKTA_ISSUER"] = values["OKTA_ISSUER"].rstrip("/")
    values["redirect_uri"] = values["PORTAL_BASE_URL"].rstrip("/") + "/auth/callback"
    return values


def _discovery(issuer: str) -> dict:
    if issuer not in _DISCOVERY:
        try:
            with urllib.request.urlopen(f"{issuer}/.well-known/openid-configuration", timeout=10) as response:
                _DISCOVERY[issuer] = json.loads(response.read())
        except OSError as error:
            raise AuthError(f"cannot reach Okta ({issuer}): {error}") from error
    return _DISCOVERY[issuer]


def login_url(session: dict) -> str:
    """Where to send the browser; state and nonce are kept in the (signed) session."""
    okta = _okta()
    session["oidc_state"], session["oidc_nonce"] = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    query = {"client_id": okta["OKTA_CLIENT_ID"], "response_type": "code", "scope": "openid email profile",
             "redirect_uri": okta["redirect_uri"], "state": session["oidc_state"], "nonce": session["oidc_nonce"]}
    return _discovery(okta["OKTA_ISSUER"])["authorization_endpoint"] + "?" + urllib.parse.urlencode(query)


def _claims(id_token: str) -> dict:
    try:
        part = id_token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError) as error:
        raise AuthError("malformed ID token") from error


def finish_login(session: dict, args: dict) -> str:
    """Callback: exchange the code, check the ID token, return the e-mail."""
    okta = _okta()
    state, nonce = session.pop("oidc_state", None), session.pop("oidc_nonce", None)
    if args.get("error"):
        raise AuthError(f"Okta: {args.get('error_description') or args['error']}")
    if not state or args.get("state") != state:
        raise AuthError("sign-in state does not match; try again")
    basic = base64.b64encode(f"{okta['OKTA_CLIENT_ID']}:{okta['OKTA_CLIENT_SECRET']}".encode()).decode()
    request = urllib.request.Request(
        _discovery(okta["OKTA_ISSUER"])["token_endpoint"], method="POST",
        data=urllib.parse.urlencode({"grant_type": "authorization_code", "code": args.get("code", ""),
                                     "redirect_uri": okta["redirect_uri"]}).encode(),
        headers={"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded",
                 "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            tokens = json.loads(response.read())
    except urllib.error.HTTPError as error:
        raise AuthError(f"Okta token exchange failed ({error.code})") from error
    except OSError as error:
        raise AuthError(f"cannot reach Okta: {error}") from error
    claims = _claims(tokens.get("id_token", ""))
    audience = claims.get("aud")
    if claims.get("iss", "").rstrip("/") != okta["OKTA_ISSUER"]:
        raise AuthError("ID token issuer does not match")
    if okta["OKTA_CLIENT_ID"] not in (audience if isinstance(audience, list) else [audience]):
        raise AuthError("ID token audience does not match")
    if float(claims.get("exp", 0)) < time.time() - 60:
        raise AuthError("ID token expired")
    if claims.get("nonce") != nonce:
        raise AuthError("ID token nonce does not match")
    email = (claims.get("email") or claims.get("preferred_username") or "").strip().lower()
    if not email:
        raise AuthError("Okta did not return an e-mail (scope email)")
    return email

