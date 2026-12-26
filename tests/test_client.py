"""Tests for the protocol client."""
import asyncio
import json
import threading
import time
from unittest.mock import patch

import pytest

from custom_components.reiri import reiri_client
from custom_components.reiri.reiri_client import (
    ReiriClient,
    ReiriCommandError,
    ReiriConnectionError,
    ReiriInvalidCredentialsError,
)

from .fake_hub import POINTS, UNIT, until


@pytest.fixture
async def client(hub):
    c = ReiriClient("127.0.0.1", "my user", "my pass word", hub.port, timeout=1)
    yield c
    await c.close()


async def test_connects_and_keeps_spaces_in_credentials(hub, client):
    assert await client.get_point_list() == POINTS
    assert hub.logins == [{"name": "my user", "passwd": "my pass word", "uuid": None}]


async def test_key_pair_made_off_the_loop_and_reused(hub, client):
    threads = []
    real = reiri_client._generate_key_pair

    def spy():
        threads.append(threading.current_thread())
        return real()

    with patch.object(reiri_client, "_generate_key_pair", spy):
        await client.get_point_list()
        await client.close()
        await client.get_point_list()
    assert len(threads) == 1 and threads[0] is not threading.main_thread()
    assert len(set(hub.public_keys)) == 1 and len(set(hub.aes_keys)) == 2


async def test_push_merges_and_notifies(hub, client):
    await client.get_point_list()
    seen = []
    client.set_push_callback(seen.append)
    await hub.push({UNIT: {"temp": 21.5}})
    await until(lambda: seen)
    assert client.points[UNIT] == {**POINTS[UNIT], "temp": 21.5}


async def test_push_ignores_noise(hub, client):
    await client.get_point_list()
    seen = []
    client.set_push_callback(seen.append)
    for text in ("not json", "[]", '["enc", null, ["cos", "zz"]]', '[null, null, ["time", {}]]'):
        await hub.push_raw(text)
    await hub.push({"dcpa1:1-09999": {"temp": 1}})  # not in the point list
    await hub.push({UNIT: {"temp": POINTS[UNIT]["temp"]}})  # no change
    assert await client.get_point_list()  # still alive, all of the above processed
    assert seen == []


async def test_reply_found_among_pushes(hub, client):
    """A push mentioning "op" is not a reply."""
    await client.get_point_list()
    task = asyncio.create_task(client.operate({UNIT: {"stat": "off"}}))
    await hub.push({UNIT: {"stat": "stop"}})
    assert await task == {"result": "OK"}


@pytest.mark.parametrize("command", ["mplist", "op"])
async def test_timeout_is_absolute_and_closes(hub, client, command):
    await client.get_point_list()
    hub.silent = {command}

    async def chatter():
        for i in range(100):
            await hub.push({UNIT: {"temp": i}})
            await asyncio.sleep(0.05)

    noise = asyncio.create_task(chatter())
    start = time.monotonic()
    with pytest.raises(ReiriConnectionError):
        await (client.get_point_list() if command == "mplist" else client.operate({UNIT: {"stat": "on"}}))
    assert time.monotonic() - start < 1.5
    noise.cancel()
    await until(lambda: not hub.sessions)

    hub.silent = set()
    assert await client.get_point_list()  # recovers


async def test_failed_handshake_leaves_no_session(hub, client):
    hub.silent = {"sys_info"}
    with pytest.raises(ReiriConnectionError):
        await client.get_point_list()
    await until(lambda: not hub.sessions)


async def test_reconnects_after_drop(hub, client):
    await client.get_point_list()
    await hub.drop()
    assert await client.get_point_list() == POINTS
    assert len(hub.sessions) == 1


async def test_rejections(hub, client):
    hub.password = "other"
    with pytest.raises(ReiriInvalidCredentialsError):
        await client.get_point_list()
    hub.login_result = "block_period"
    with pytest.raises(reiri_client.ReiriAuthError) as err:
        await client.get_point_list()
    assert not isinstance(err.value, ReiriInvalidCredentialsError)
    await until(lambda: not hub.sessions)


async def test_refused_command(hub, client):
    hub.op_result = "no_auth"
    with pytest.raises(ReiriCommandError):
        await client.operate({UNIT: {"stat": "on"}})


async def test_close_leaves_no_task(hub, client):
    await client.get_point_list()
    await client.close()
    assert not [t for t in asyncio.all_tasks() if t.get_name() == "reiri reader"]
    assert json.dumps(client.points)  # last state is kept
