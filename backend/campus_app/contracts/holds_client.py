"""M2/M3 client for the private D resource service. No proxies or redirects."""

import json
from http.client import HTTPConnection, HTTPSConnection
from http.client import HTTPException as HTTPProtocolError
from typing import Literal
from urllib.parse import quote, urlsplit

from fastapi import HTTPException

from campus_app import config
from campus_app.contracts.types import M2_PATH, M3_PATH, AgentRelease, HoldState


def acquire_classroom_hold(application_id: str, comment: str, credential: str) -> dict:
    return _request(
        "PUT",
        f"{M2_PATH}/{quote(application_id, safe='')}",
        credential,
        application_id,
        "approved",
        {"comment": comment},
    )


def release_classroom_hold(
    application_id: str, credential: str, action_id: str | None = None
) -> dict:
    return _request(
        "DELETE",
        f"{M2_PATH}/{quote(application_id, safe='')}",
        credential,
        application_id,
        "cancelled",
        AgentRelease(action_id=action_id).model_dump() if action_id else None,
    )


def change_repair_hold(order_id: str, method: Literal["PUT", "DELETE"], credential: str) -> dict:
    expected = "in_repair" if method == "PUT" else "accepted"
    return _request(
        method,
        f"{M3_PATH}/{quote(order_id, safe='')}",
        credential,
        order_id,
        expected,
        None,
    )


def _request(method, path, credential, source_id, expected, body):
    service = urlsplit(config.RESOURCE_SERVICE_URL)
    if service.scheme not in {"http", "https"} or not service.hostname:
        raise HTTPException(503, "空间服务地址配置有误")
    connection_type = HTTPSConnection if service.scheme == "https" else HTTPConnection
    connection = connection_type(service.hostname, service.port, timeout=5)
    try:
        connection.request(
            method,
            path,
            body=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {credential}"},
        )
        response = connection.getresponse()
        payload = json.loads(response.read())
        if 400 <= response.status < 500 and isinstance(payload, dict):
            raise HTTPException(response.status, payload.get("detail", "空间操作被拒绝"))
        if response.status == 200:
            result = HoldState.model_validate(payload)
            if result.id == source_id and result.status == expected:
                return payload
    except (OSError, HTTPProtocolError, ValueError) as error:
        raise HTTPException(503, "未收到空间服务确认，请刷新状态或重试") from error
    finally:
        connection.close()
    raise HTTPException(503, "未收到空间服务确认，请刷新状态或重试")
