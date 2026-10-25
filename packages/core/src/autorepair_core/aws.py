"""Requêtes signées AWS Signature V4.

Stockage objet compatible S3, partagé par la copie WORM du journal d'audit (F-33) et la source
de fichiers en lecture seule (F-07) : AWS, Scaleway, OVH, MinIO, adressage par chemin
(`/compartiment/clé`). Et AWS KMS, qui protège les clés de chiffrement des tenants.
"""

import hashlib
import hmac
from datetime import UTC, datetime
from urllib.parse import quote, urlsplit

import httpx

EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


def _hmac(key: bytes, message: str) -> bytes:
    return hmac.new(key, message.encode(), hashlib.sha256).digest()


def sigv4_authorization(
    *,
    method: str,
    host: str,
    path: str,
    headers: dict[str, str],
    payload_sha256: str,
    access_key: str,
    secret_key: str,
    region: str,
    when: datetime,
    query: str = "",
    service: str = "s3",
) -> str:
    """En-tête `Authorization` AWS Signature V4. `headers` doit contenir tous les en-têtes
    signés sauf `host`, déjà fourni."""
    date = when.strftime("%Y%m%d")
    signed = {"host": host, **{k.lower(): v.strip() for k, v in headers.items()}}
    names = sorted(signed)
    canonical = "\n".join(
        [
            method,
            path,
            query,
            "".join(f"{name}:{signed[name]}\n" for name in names),
            ";".join(names),
            payload_sha256,
        ]
    )
    scope = f"{date}/{region}/{service}/aws4_request"
    to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            when.strftime("%Y%m%dT%H%M%SZ"),
            scope,
            hashlib.sha256(canonical.encode()).hexdigest(),
        ]
    )
    key = _hmac(f"AWS4{secret_key}".encode(), date)
    for part in (region, service, "aws4_request"):
        key = _hmac(key, part)
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    return (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
        f"SignedHeaders={';'.join(names)}, Signature={signature}"
    )


def canonical_query(params: dict[str, str]) -> str:
    """Paramètres triés et encodés comme SigV4 l'exige."""
    return "&".join(
        f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}" for k, v in sorted(params.items())
    )


def object_path(bucket: str, key: str = "") -> str:
    return f"/{quote(bucket)}/{quote(key)}" if key else f"/{quote(bucket)}"


async def s3_request(
    *,
    endpoint: str,
    region: str,
    access_key: str,
    secret_key: str,
    method: str,
    path: str,
    data: bytes = b"",
    headers: dict[str, str] | None = None,
    params: dict[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    max_body: int | None = None,
) -> httpx.Response:
    """Requête signée. Les erreurs réseau (`httpx.HTTPError`) remontent à l'appelant. Aucune
    redirection n'est suivie : la signature ne vaut que pour l'hôte configuré. Avec
    `max_body`, le corps est lu en flux et tronqué : un serveur qui ignorerait l'en-tête Range
    ne peut pas saturer la mémoire."""
    now = datetime.now(UTC)
    endpoint = endpoint.rstrip("/")
    payload_sha256 = hashlib.sha256(data).hexdigest()
    query = canonical_query(params or {})
    signed = {
        **(headers or {}),
        "x-amz-content-sha256": payload_sha256,
        "x-amz-date": now.strftime("%Y%m%dT%H%M%SZ"),
    }
    signed["authorization"] = sigv4_authorization(
        method=method,
        host=urlsplit(endpoint).netloc,
        path=path,
        headers=signed,
        payload_sha256=payload_sha256,
        access_key=access_key,
        secret_key=secret_key,
        region=region,
        when=now,
        query=query,
    )
    url = f"{endpoint}{path}" + (f"?{query}" if query else "")
    async with httpx.AsyncClient(transport=transport, timeout=60) as http:
        if max_body is None:
            return await http.request(method, url, content=data or None, headers=signed)
        async with http.stream(method, url, content=data or None, headers=signed) as response:
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk[: max_body - len(body)])
                if len(body) >= max_body:
                    break
            return httpx.Response(
                response.status_code, headers=response.headers, content=bytes(body)
            )
