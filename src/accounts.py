"""Managed Supabase Auth transport and private workspace registration."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from uuid import UUID
from .discovery import NoRedirect

class AuthError(Exception):
    pass

def configured():
    return bool(re.fullmatch(r"https://[a-z0-9]+\.supabase\.co",os.getenv("SUPABASE_AUTH_URL",""))
                and os.getenv("SUPABASE_AUTH_ANON_KEY",""))

def public_url():
    value=os.getenv("JOB_AGENT_PUBLIC_URL","https://job.trademindset.in").rstrip("/")
    if not re.fullmatch(r"https://[a-z0-9.-]+(?::[0-9]+)?",value):
        raise AuthError("Invalid public URL")
    return value

def call(path, method="POST", payload=None, token=None):
    if not configured() or not path.startswith(("/signup","/token","/recover","/user","/factors")):
        raise AuthError("Authentication unavailable")
    headers={"apikey":os.environ["SUPABASE_AUTH_ANON_KEY"],"Content-Type":"application/json"}
    if token:
        headers["Authorization"]="Bearer "+token
    data=json.dumps(payload).encode() if payload is not None else None
    req=urllib.request.Request(os.environ["SUPABASE_AUTH_URL"]+"/auth/v1"+path,
                               data=data,headers=headers,method=method)
    try:
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=12) as response:
            return json.loads(response.read(200_000))
    except (ValueError, OSError, urllib.error.URLError):
        raise AuthError("Authentication request failed") from None

def pkce():
    verifier=secrets.token_urlsafe(48)
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier,challenge

def redirect_query():
    return "?"+urllib.parse.urlencode({"redirect_to":public_url()+"/auth/callback"})

def identity(user):
    if not isinstance(user,dict) or not user.get("email_confirmed_at"):
        raise AuthError("Verified email required")
    try:
        return str(UUID(user["id"]))
    except (KeyError, ValueError, TypeError):
        raise AuthError("Invalid identity") from None

def rate_limit(url, address, secret):
    """Atomic shared limit across serverless instances. Fail closed on database errors."""
    import psycopg
    key=hmac.new(secret.encode(),address.encode(),hashlib.sha256).hexdigest()
    try:
        with psycopg.connect(url,autocommit=True,connect_timeout=8,prepare_threshold=None) as conn:
            row=conn.execute("""INSERT INTO job_agent_private.auth_rate_limits(key,window_start,attempts)
                VALUES (%s,now(),1) ON CONFLICT(key) DO UPDATE SET
                attempts=CASE WHEN auth_rate_limits.window_start < now()-interval '15 minutes'
                    THEN 1 ELSE auth_rate_limits.attempts+1 END,
                window_start=CASE WHEN auth_rate_limits.window_start < now()-interval '15 minutes'
                    THEN now() ELSE auth_rate_limits.window_start END RETURNING attempts""",(key,)).fetchone()
            return row[0] <= 20
    except Exception:
        return False
