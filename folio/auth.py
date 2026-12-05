"""Supabase Google identity with PKCE and encrypted, server-side token storage."""

import base64
import hashlib
import secrets
import time
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import HTTPException

from folio.store import now, token_hash, uid


class GoogleAuth:
    def __init__(self, store, settings):
        self.store, self.settings = store, settings
        self.base = settings.supabase_url.rstrip("/")
        self.key = settings.supabase_publishable_key.get_secret_value()
        self.enabled = settings.auth_provider == "supabase_google"
        if self.enabled and (
            urlsplit(self.base).scheme != "https"
            or not (urlsplit(self.base).hostname or "").endswith(".supabase.co")
            or not self.key
        ):
            raise ValueError("Configure SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY for Google sign-in.")
        self.cached_config = None
        self.config_until = 0

    def headers(self, access=None):
        return {"apikey": self.key, **({"Authorization": "Bearer " + access} if access else {})}

    def call(self, method, path, payload=None, access=None):
        try:
            with httpx.Client(timeout=10, trust_env=False) as client:
                response = client.request(
                    method, self.base + "/auth/v1/" + path, headers=self.headers(access), json=payload
                )
            if response.status_code in {400, 401, 403}:
                raise HTTPException(401, "Google sign-in could not be verified. Please sign in again.")
            response.raise_for_status()
            data = response.json() if response.content else {}
            if not isinstance(data, dict):
                raise ValueError("Invalid auth response")
            return data
        except (httpx.HTTPError, ValueError):
            raise HTTPException(503, "Sign-in is temporarily unavailable. Please try again.") from None

    def config(self):
        if not self.enabled:
            return {"provider": "local", "google_ready": False}
        if self.cached_config is None or time.monotonic() >= self.config_until:
            try:
                data = self.call("GET", "settings")
                ready = data.get("external", {}).get("google") is True
            except HTTPException:
                ready = False
            self.cached_config = {"provider": "supabase_google", "google_ready": ready}
            self.config_until = time.monotonic() + 30
        return self.cached_config

    def start(self):
        if not self.enabled or not self.config()["google_ready"]:
            raise HTTPException(503, "Google sign-in is being set up. You can explore a sample portfolio meanwhile.")
        flow = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        with self.store.db() as db:
            db.execute("DELETE FROM auth_flows WHERE expires<?", (time.time(),))
            db.execute(
                "DELETE FROM auth_sessions WHERE token IN (SELECT token FROM sessions WHERE expires<?)", (time.time(),)
            )
            db.execute("DELETE FROM sessions WHERE expires<?", (time.time(),))
            db.execute(
                "INSERT INTO auth_flows VALUES(?,?,?)", (token_hash(flow), self.encrypt(verifier), time.time() + 600)
            )
        query = urlencode(
            {
                "provider": "google",
                "redirect_to": self.settings.app_base_url.rstrip("/") + "/auth/google/callback",
                "code_challenge": challenge,
                "code_challenge_method": "s256",
                "scopes": "openid email profile",
            }
        )
        return flow, self.base + "/auth/v1/authorize?" + query

    def encrypt(self, text):
        return self.store.cipher.encrypt(text.encode()).decode()

    def decrypt(self, text):
        return self.store.cipher.decrypt(text.encode()).decode()

    def session_tokens(self, data):
        access, refresh = data.get("access_token"), data.get("refresh_token")
        try:
            lifetime = int(data.get("expires_in", 3600))
        except (TypeError, ValueError):
            lifetime = 0
        if not isinstance(access, str) or not access or not isinstance(refresh, str) or not refresh or lifetime <= 0:
            raise HTTPException(503, "The sign-in provider returned an incomplete session. Please sign in again.")
        return access, refresh, min(lifetime, 86400)

    def verified_user(self, access):
        user = self.call("GET", "user", access=access)
        if (
            not user.get("id")
            or not user.get("email")
            or not user.get("email_confirmed_at")
            or not isinstance(user.get("identities"), list)
            or not any(isinstance(i, dict) and i.get("provider") == "google" for i in user.get("identities", []))
        ):
            raise HTTPException(401, "A verified Google account is required.")
        return user

    def complete(self, flow, code):
        if not self.enabled or not flow or not code or len(flow) > 200 or len(code) > 2000:
            raise HTTPException(400, "This sign-in link is invalid. Please start again.")
        with self.store.db() as db:
            db.begin_write()
            saved = db.execute(
                "SELECT * FROM auth_flows WHERE token=? AND expires>?", (token_hash(flow), time.time())
            ).fetchone()
            if not saved:
                raise HTTPException(400, "This sign-in attempt expired or was already used.")
            db.execute("DELETE FROM auth_flows WHERE token=?", (token_hash(flow),))
        data = self.call(
            "POST", "token?grant_type=pkce", {"auth_code": code, "code_verifier": self.decrypt(saved["verifier"])}
        )
        access, refresh, lifetime = self.session_tokens(data)
        user = self.verified_user(access)
        email = user["email"].lower()
        with self.store.db() as db:
            db.begin_write()
            identity = db.execute("SELECT user_id FROM auth_identities WHERE auth_id=?", (user["id"],)).fetchone()
            account = (
                db.execute("SELECT id,email FROM users WHERE id=?", (identity["user_id"],)).fetchone()
                if identity
                else db.execute("SELECT id,email FROM users WHERE email=?", (email,)).fetchone()
            )
            if not account:
                account = {"id": uid(), "email": email}
                db.execute("INSERT INTO users VALUES(?,?,?,?)", (account["id"], email, "", now()))
            if not identity:
                existing = db.execute(
                    "SELECT auth_id FROM auth_identities WHERE user_id=?", (account["id"],)
                ).fetchone()
                if existing and existing["auth_id"] != user["id"]:
                    raise HTTPException(409, "This account is already linked to another identity.")
                db.execute("INSERT INTO auth_identities VALUES(?,?)", (account["id"], user["id"]))
            token = secrets.token_urlsafe(32)
            hashed = token_hash(token)
            db.execute("INSERT INTO sessions VALUES(?,?,?)", (hashed, account["id"], time.time() + 7 * 86400))
            db.execute(
                "INSERT INTO auth_sessions VALUES(?,?,?,?,?)",
                (
                    hashed,
                    user["id"],
                    self.encrypt(access),
                    self.encrypt(refresh),
                    time.time() + lifetime,
                ),
            )
        return token

    def validate_session(self, hashed):
        saved = self.store.one("SELECT * FROM auth_sessions WHERE token=?", (hashed,))
        if not saved:
            return  # Existing local/demo sessions are explicitly separate.
        if saved["expires"] < time.time() + 30:
            with self.store.db() as db:
                db.begin_write()
                saved = db.execute("SELECT * FROM auth_sessions WHERE token=?", (hashed,)).fetchone()
                if not saved:
                    raise HTTPException(401, "Sign in to continue")
                if saved["expires"] < time.time() + 30:
                    data = self.call(
                        "POST",
                        "token?grant_type=refresh_token",
                        {"refresh_token": self.decrypt(saved["refresh_token"])},
                    )
                    access, refresh, lifetime = self.session_tokens(data)
                    user = self.verified_user(access)
                    if user["id"] != saved["auth_id"]:
                        raise HTTPException(401, "Session identity changed. Please sign in again.")
                    db.execute(
                        "UPDATE auth_sessions SET access_token=?,refresh_token=?,expires=? WHERE token=?",
                        (
                            self.encrypt(access),
                            self.encrypt(refresh),
                            time.time() + lifetime,
                            hashed,
                        ),
                    )
            saved = self.store.one("SELECT * FROM auth_sessions WHERE token=?", (hashed,))
        user = self.verified_user(self.decrypt(saved["access_token"]))
        if user["id"] != saved["auth_id"]:
            raise HTTPException(401, "Session identity changed. Please sign in again.")

    def logout(self, hashed):
        saved = self.store.one("SELECT access_token FROM auth_sessions WHERE token=?", (hashed,))
        try:
            if saved:
                self.call("POST", "logout?scope=local", access=self.decrypt(saved["access_token"]))
        finally:
            with self.store.db() as db:
                db.execute("DELETE FROM auth_sessions WHERE token=?", (hashed,))
                db.execute("DELETE FROM sessions WHERE token=?", (hashed,))
