"""WebSocket: pushes realtime events (runs, executions, approvals, notifications) to the UI.

Workers and API processes publish to Redis; each WebSocket connection subscribes and
forwards messages. Authentication uses the short-lived access token as a query parameter
(browsers cannot set headers on WebSocket requests).
"""
import asyncio
import json
import logging
import uuid

import redis.asyncio as aioredis
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.config import settings
from app.core.security import decode_access_token
from app.services.realtime import CHANNEL

router = APIRouter()
log = logging.getLogger(__name__)


@router.websocket("/ws")
async def realtime(websocket: WebSocket):
    data = decode_access_token(websocket.query_params.get("token", ""))
    if not data:
        await websocket.close(code=4401)
        return
    user_id = data["sub"]
    await websocket.accept()
    client = aioredis.from_url(settings.redis_url, decode_responses=True)
    pubsub = client.pubsub()
    await pubsub.subscribe(CHANNEL)

    async def pump():
        async for message in pubsub.listen():
            if message.get("type") != "message":
                continue
            try:
                payload = json.loads(message["data"])
            except ValueError:
                continue
            if payload.get("kind") == "notification":
                target = (payload.get("data") or {}).get("user_id")
                if target and target != user_id:
                    continue
            await websocket.send_text(json.dumps(payload))

    async def keepalive():
        while True:
            msg = await websocket.receive_text()  # raises on disconnect
            if msg == "ping":
                await websocket.send_text('{"kind":"pong"}')

    tasks = [asyncio.create_task(pump()), asyncio.create_task(keepalive())]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
    except WebSocketDisconnect:
        pass
    finally:
        for t in tasks:
            t.cancel()
        try:
            await pubsub.unsubscribe(CHANNEL)
            await pubsub.aclose()
            await client.aclose()
        except Exception:
            pass
