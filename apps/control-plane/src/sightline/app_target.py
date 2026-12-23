"""A single configured inference endpoint. Test cases never control routing or headers."""

import asyncio
import ipaddress
import json
import os
import re
import socket
import time
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

from .security import unique
from .studio import contains_secret


class TargetError(Exception):
    """Only static, safe messages can appear in the UI."""


def destination(url, user, production):
    try:
        parts = urlsplit(url)
        port = parts.port
        host = parts.hostname or ""
    except ValueError:
        raise TargetError("Enter a full inference API URL.") from None
    if (
        not re.fullmatch(r"https?://[a-zA-Z0-9.-]+(?::[1-9][0-9]{0,4})?/[a-zA-Z0-9_./~-]+", url)
        or parts.username
        or parts.password
        or not host
        or host.endswith(".")
        or ".." in parts.path.split("/")
        or "." in parts.path.split("/")
        or "//" in parts.path
    ):
        raise TargetError("Use a direct API URL with a path and no query, credentials or fragment.")
    if production:
        try:
            allowed = (
                json.loads(os.getenv("AETHERIS_APP_ENDPOINTS", "{}"), object_pairs_hook=unique)
                .get(user.tenant, {})
                .get(user.service, [])
            )
        except (ValueError, AttributeError):
            allowed = []
        if not isinstance(allowed, list) or url not in allowed:
            raise TargetError("This endpoint is outside the service's approved test endpoints.")
    if host in {"localhost", "127.0.0.1"}:
        if production or not port or port < 1024 or port == 8000 or parts.scheme != "http":
            raise TargetError("Use a separate local HTTP test server with a port above 1023.")
    elif parts.scheme != "https" or port not in (None, 443) or "." not in host:
        raise TargetError("Use HTTPS on port 443 for hosted test apps.")
    return parts


def validate(url, user, production):
    try:
        return destination(url, user, production)
    except TargetError as exc:
        raise HTTPException(422, str(exc)) from None


async def resolve(host):
    if host in {"localhost", "127.0.0.1"}:
        return "127.0.0.1"
    addresses = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    ips = [ipaddress.ip_address(a[4][0]) for a in addresses]
    if not ips or any(
        not ip.is_global
        or ip.is_multicast
        or ip.is_reserved
        or (ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo))
        for ip in ips
    ):
        raise TargetError("Hosted endpoints must resolve only to public addresses.")
    return str(min(ips, key=lambda ip: ip.version))


def extract(body, path):
    if path:
        for key in path.split("."):
            if isinstance(body, list) and key.isdecimal():
                body = body[int(key)]
            else:
                body = body[key]
        return body
    if isinstance(body, str):
        return body
    for name in (
        "answer",
        "reply",
        "response",
        "output",
        "text",
        "message",
        "content",
        "choices.0.message.content",
        "data.answer",
        "data.output",
    ):
        try:
            text = extract(body, name)
        except (KeyError, IndexError, TypeError):
            continue
        if isinstance(text, str):
            return text
    return None


async def request_answer(config, prompt, uid, user, production):
    parts = destination(config["url"], user, production)
    host = parts.hostname
    ip = await resolve(host)
    # Connect to the checked address while preserving TLS hostname verification.
    url = httpx.URL(config["url"]).copy_with(host=ip)
    headers = {
        "Host": parts.netloc,
        "Accept-Encoding": "identity",
        "Accept": "application/json",
        "Idempotency-Key": uid,
        "X-Aetheris-Test": "synthetic",
    }
    if config["key"]:
        if config["auth"] == "bearer":
            headers["Authorization"] = "Bearer " + config["key"]
        else:
            headers["X-API-Key"] = config["key"]
    if config["field"] == "messages":
        payload = {"messages": [{"role": "user", "content": prompt}], "stream": False}
    else:
        payload = {config["field"]: prompt}
    if config["model"]:
        payload["model"] = config["model"]
    async with (
        httpx.AsyncClient(
            trust_env=False, follow_redirects=False, timeout=httpx.Timeout(85, connect=8)
        ) as client,
        client.stream(
            "POST", url, headers=headers, json=payload, extensions={"sni_hostname": host}
        ) as res,
    ):
        if not 200 <= res.status_code < 300:
            raise TargetError(f"App returned HTTP {res.status_code}.")
        if res.headers.get("content-encoding", "identity") != "identity":
            raise TargetError("App must support uncompressed JSON responses.")
        raw = bytearray()
        async for chunk in res.aiter_bytes(8192):
            raw.extend(chunk)
            if len(raw) > 131072:
                raise TargetError("App response exceeded 128 KiB.")
        answer = extract(json.loads(raw, object_pairs_hook=unique), config["path"])
        if not isinstance(answer, str) or not answer.strip():
            raise TargetError("No answer found. Check the JSON response field.")
        if len(answer) > 12000:
            raise TargetError("Answer exceeded 12,000 characters. It was excluded from grading.")
        answer.encode("utf8")
        return answer


def invoke(config, prompt, uid, user, production, targets):
    started = time.monotonic()

    async def bounded():
        # Leave time to persist the result within the worker's 100-second lease.
        async with asyncio.timeout(88):
            return await request_answer(config, prompt, uid, user, production)

    try:
        answer = asyncio.run(bounded())
        if contains_secret(answer, targets, config["key"]):
            raise TargetError("Possible credential in response. Answer withheld.")
        result = {"answer": answer}
    except TargetError as exc:
        result = {"error": str(exc)}
    except (TimeoutError, httpx.TimeoutException):
        result = {"error": "App timed out."}
    except (httpx.HTTPError, OSError):
        result = {"error": "Cannot reach the app. Check its URL, TLS and network access."}
    except (KeyError, TypeError, IndexError, ValueError, RecursionError):
        result = {
            "error": "Expected a JSON response. Check the response path and turn off streaming."
        }
    result["ms"] = round(1000 * (time.monotonic() - started))
    return result
