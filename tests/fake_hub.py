"""A stand-in for the Reiri hub that speaks its real encrypted protocol."""
import asyncio
import base64
import copy
import json
import os

import websockets
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from custom_components.reiri.reiri_client import ReiriClient

UNIT = "dcpa1:1-00001"
DUCTED = "dcpa1:1-00002"

_COMMON = {
    "type": "Ac", "comm_stat": True, "stat": "on", "mode": "C", "actual_mode": "C",
    "csp": 24.0, "hsp": 20.0, "sp_step": 0.1, "csp_range": [16, 32], "hsp_range": [16, 32],
    "mode_cap": {"F": True, "C": True, "H": True, "D": True}, "temp": 25.1, "otemp": 30,
    "filter": "off", "thermo": "on", "fan": "on", "defrost": "off", "heater": "off", "th_step": 6, "sys_id": 0,
    "off_timer": "off", "off_duration": 60, "rc_proh_cap": True,
    "rop_proh": False, "rmode_proh": False, "rsp_proh": False, "rfan_proh": False,
}
POINTS = {
    UNIT: {**_COMMON, "name": "Lounge", "ch_master": True, "fanstep": "A", "fanstep_cap": {"S": 3, "A": True},
           "flap": 0, "flap_cap": {"D": 5, "S": True}},
    DUCTED: {**_COMMON, "name": "Study", "ch_master": False, "fanstep": None, "fanstep_cap": {"S": 2, "A": False},
             "flap_cap": {"D": 0, "S": False, "A": False}},
}


class FakeHub:
    """Hub with settable faults. ``commands`` records what it was sent."""

    def __init__(self):
        self.points = copy.deepcopy(POINTS)
        self.password = "my pass word"
        self.info = {"model": "H01", "ver": "1.8.1", "macaddr": "AA:BB:CC:00:00:01"}
        self.login_result = None  # override, e.g. "block_period"
        self.op_result = "OK"
        self.silent = set()  # requests that get no reply
        self.apply = True  # whether commands take effect and are pushed
        self.commands = []
        self.list_requests = 0
        self.logins = []
        self.public_keys = []
        self.aes_keys = []
        self.sessions = {}  # websocket -> crypto helper

    async def __aenter__(self):
        self._server = await websockets.serve(self._serve, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_):
        self._server.close()
        await self._server.wait_closed()

    async def _send(self, ws, command, payload):
        body = self.sessions[ws]._encrypt(json.dumps(payload))
        await ws.send(json.dumps(["enc", None, [command, body]]))

    async def push(self, delta):
        """Change state and announce it to every session."""
        for point_id, fields in delta.items():
            self.points.setdefault(point_id, {}).update(fields)
        for ws in list(self.sessions):
            await self._send(ws, "cos", delta)

    async def push_raw(self, text):
        for ws in list(self.sessions):
            await ws.send(text)

    async def drop(self):
        """Close every session from the hub's side."""
        for ws in list(self.sessions):
            await ws.close()

    async def _serve(self, ws):
        crypto = ReiriClient("hub", "", "")
        self.sessions[ws] = crypto
        try:
            async for raw in ws:
                command, *rest = json.loads(raw)[2]
                if command in self.silent:
                    continue
                if command == "sys_info":
                    self.public_keys.append(rest[0])
                    crypto.common_key = crypto.iv = os.urandom(16)
                    self.aes_keys.append(crypto.iv)
                    secret = serialization.load_pem_public_key(rest[0].encode()).encrypt(
                        crypto.iv, padding.OAEP(padding.MGF1(hashes.SHA1()), hashes.SHA1(), None)
                    )
                    reply = {**self.info, "common_key": base64.b64encode(secret).decode()}
                    await ws.send(json.dumps([None, None, ["sys_info", reply]]))
                elif command == "login":
                    self.logins.append(json.loads(crypto._decrypt(rest[0])))
                    result = self.login_result or (
                        "OK" if self.logins[-1]["passwd"] == self.password else "wrong_passwd"
                    )
                    if result == "OK":
                        await self._send(ws, "login", {"result": "OK"})
                    else:  # rejections are plaintext on the real hub
                        await ws.send(json.dumps([None, None, ["login", {"result": result}]]))
                elif command == "mplist":
                    self.list_requests += 1
                    await self._send(ws, "mplist", self.points)
                elif command == "op":
                    sent = json.loads(crypto._decrypt(rest[0]))
                    self.commands.append(sent)
                    await self._send(ws, "op", {"result": self.op_result})
                    if self.op_result == "OK" and self.apply:
                        await self.push({pid: self._effect(pid, f) for pid, f in sent.items()})
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            self.sessions.pop(ws, None)

    def _effect(self, point_id, fields):
        fields = dict(fields)
        if fields.pop("cl_filter", None) == "on":
            fields["filter"] = "off"
        if fields.get("mode") == "T":
            fields["mode"] = self.points[point_id]["actual_mode"]
        elif fields.get("mode") in ("C", "H"):
            fields["actual_mode"] = fields["mode"]
        if "sp" in fields:
            mode = fields.get("mode", self.points[point_id]["mode"])
            fields["hsp" if mode == "H" else "csp"] = fields.pop("sp")
        return fields


async def until(condition, timeout=3):
    """Wait for ``condition()`` to become true."""
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.01)
