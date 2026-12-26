import asyncio
import json
import logging
import base64
from cryptography.hazmat.primitives.asymmetric import rsa, padding as asym_padding
from cryptography.hazmat.primitives import serialization, hashes
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives import padding as sym_padding
# Import by name: "import websockets" alone defers these to first use, which
# would be on the event loop.
from websockets import connect as ws_connect
from websockets.exceptions import ConnectionClosed

_LOGGER = logging.getLogger(__name__)

class ReiriError(Exception):
    """Base exception for Reiri errors."""
    pass

class ReiriConnectionError(ReiriError):
    """Exception for connection failures."""
    pass

class ReiriAuthError(ReiriError):
    """Exception for authentication failures."""
    pass

class ReiriInvalidCredentialsError(ReiriAuthError):
    """The controller rejected the username or password."""

class ReiriCommandError(ReiriError):
    """The controller refused a request."""

# Login result codes returned by the controller (see vendor webapp Controller.js).
LOGIN_OK = "OK"
LOGIN_BAD_CREDENTIALS = ("wrong_passwd", "no_acname")
LOGIN_BLOCKED = "block_period"  # 3 second lockout after a failed attempt


def _generate_key_pair():
    """Generate an RSA key pair; return the private key and PKCS#1 public PEM.

    CPU-heavy (a second or more on low-power hardware), so it must not be
    called on the event loop.
    """
    private_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
        backend=default_backend()
    )
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.PKCS1
    ).decode('utf-8')
    return private_key, public_pem


class ReiriClient:
    def __init__(self, ip, username, password, port=52001, timeout=30):
        self.ip = ip
        self.port = port
        self.username = username
        self.password = password
        self.uri = f"ws://{self.ip}:{self.port}/"
        self.websocket = None
        self.private_key = None
        self.public_pem = None
        self.common_key = None
        self.iv = None
        self._lock = asyncio.Lock()
        self.timeout = timeout
        # Result code from the most recent login reply, e.g. "OK", "wrong_passwd",
        # "block_period". None if no reply has been received yet.
        self.last_login_result = None
        # What the controller says about itself: "model", "ver", "macaddr", ...
        self.info = {}
        # Latest known state of every unit: the last point list plus the change
        # of state ("cos") pushes received since. Replaced, never mutated.
        self.points = {}
        self._push_callback = None
        self._reader_task = None
        self._pending = None  # (command, future) for the request in flight

    def set_push_callback(self, callback):
        """Call ``callback(points)`` whenever a push changes a unit's state."""
        self._push_callback = callback

    async def connect(self):
        """Connect to the Reiri controller.

        Closes the socket on failure: the controller has a small session pool
        and goes silent if sessions are left open.
        """
        _LOGGER.debug(f"Initiating connection to {self.uri}")
        try:
            # Before opening the socket, so no hub session is held meanwhile.
            await self._ensure_key_pair()
            self.websocket = await asyncio.wait_for(ws_connect(self.uri), timeout=self.timeout)
            _LOGGER.info(f"Connected to {self.uri}")
            await self._handshake()
        except (asyncio.TimeoutError, OSError) as e:
            _LOGGER.debug("Failed to connect to %s: %s", self.uri, e)
            await self.close()
            raise ReiriConnectionError(f"Connection failed: {e}") from e
        except ReiriError as e:
            await self.close()
            raise ReiriConnectionError(str(e)) from e
        except Exception as e:
            _LOGGER.exception(f"Unexpected error during connection: {e}")
            await self.close()
            raise ReiriConnectionError(f"Unexpected connection error: {e}") from e

    async def _ensure_key_pair(self):
        """Create the RSA key pair on first use, off the event loop.

        The pair is kept for the life of the client and reused on reconnect;
        the controller still issues a new AES key for every connection.
        """
        if self.private_key is None:
            loop = asyncio.get_running_loop()
            self.private_key, self.public_pem = await loop.run_in_executor(
                None, _generate_key_pair
            )

    async def _handshake(self):
        """Perform RSA handshake to exchange keys."""
        _LOGGER.debug("Starting handshake...")
        try:
            # Send Public Key
            msg = [None, None, ["sys_info", self.public_pem]]
            await self.websocket.send(json.dumps(msg))

            # Receive Common Key. The timeout covers the whole wait, not each frame.
            async with asyncio.timeout(self.timeout):
                while True:
                    response = await self.websocket.recv()
                    data = json.loads(response)
                    if isinstance(data, list) and len(data) > 2 and isinstance(data[2], list):
                        cmd = data[2][0]
                        payload = data[2][1]
                        if cmd == "sys_info" and isinstance(payload, dict) and "common_key" in payload:
                            ciphertext = base64.b64decode(payload["common_key"])
                            self.common_key = self.private_key.decrypt(
                                ciphertext,
                                asym_padding.OAEP(
                                    mgf=asym_padding.MGF1(algorithm=hashes.SHA1()),
                                    algorithm=hashes.SHA1(),
                                    label=None
                                )
                            )
                            self.iv = self.common_key
                            self.info = {k: v for k, v in payload.items() if k != "common_key"}
                            _LOGGER.debug("Handshake successful, common key received")
                            break
        except asyncio.TimeoutError:
            raise ReiriAuthError("Handshake timed out")
        except Exception as e:
            raise ReiriAuthError(f"Handshake failed: {e}") from e

    async def _recv_command(self, expected):
        """Read the socket directly until a ``expected`` message arrives.

        Only for use during login, before the reader task takes over.

        Messages are shaped ``[param1, param2, [command, payload]]``. Anything
        that does not parse or names a different command (e.g. unsolicited
        pushes) is skipped. Returns the parsed message; raises
        asyncio.TimeoutError if nothing matching arrives within ``timeout``.
        The timeout covers the whole wait; skipped messages do not extend it.
        """
        async with asyncio.timeout(self.timeout):
            while True:
                response = await self.websocket.recv()
                try:
                    data = json.loads(response)
                except (TypeError, ValueError):
                    _LOGGER.debug("Ignoring non-JSON message from controller")
                    continue
                if (
                    isinstance(data, list)
                    and len(data) > 2
                    and isinstance(data[2], list)
                    and data[2]
                    and data[2][0] == expected
                ):
                    return data
                _LOGGER.debug("Ignoring unexpected message while waiting for %r", expected)

    @staticmethod
    def _payload(data):
        """Return the payload element of a parsed message, or None."""
        return data[2][1] if len(data[2]) > 1 else None

    async def login(self):
        """Login to the controller."""
        if not self.common_key:
            raise ReiriAuthError("Not connected or handshake failed")

        _LOGGER.debug(f"Attempting login for user: {self.username}")
        payload = {
            "name": self.username,
            "passwd": self.password,
            "uuid": None
        }
        # The controller expects compact JSON. Use separators rather than
        # stripping spaces, which would alter credentials that contain them.
        login_data = json.dumps(payload, separators=(",", ":"))
        
        try:
            encrypted_payload = self._encrypt(login_data)
            msg = ["enc", None, ["login", encrypted_payload]]
            
            await self.websocket.send(json.dumps(msg))
            
            # Wait for login response
            try:
                data = await self._recv_command("login")
            except asyncio.TimeoutError:
                raise ReiriAuthError("Login response timeout")

            payload = self._payload(data)
            if data[0] == "enc":
                resp_json = json.loads(self._decrypt(payload))
            else:
                # The controller answers a rejected login in plaintext,
                # e.g. [null, null, ["login", {"result": "wrong_passwd"}]].
                resp_json = payload if isinstance(payload, dict) else {"result": payload}

            result = resp_json.get("result")
            self.last_login_result = result if isinstance(result, str) else str(resp_json)

            # Only an encrypted "OK" is ever treated as success.
            if data[0] == "enc" and result == LOGIN_OK:
                _LOGGER.info("Login successful")
                # From here on the reader owns the socket.
                self._reader_task = asyncio.create_task(
                    self._read_loop(self.websocket), name="reiri reader"
                )
                return True

            _LOGGER.error("Login rejected by controller: %s", self.last_login_result)
            return False

        except ReiriAuthError:
            raise
        except Exception as e:
            _LOGGER.error(f"Login error: {e}")
            raise ReiriAuthError(f"Login error: {e}") from e

    def _is_websocket_open(self):
        """Check if the websocket is open, handling different websockets API versions."""
        try:
            return not self.websocket.closed
        except AttributeError:
            pass
        try:
            return self.websocket.close_code is None
        except AttributeError:
            return False  # unknown state, assume closed

    async def ensure_connected(self):
        """Ensure that the connection is active and authenticated."""
        if (
            self.websocket
            and self._is_websocket_open()
            and self._reader_task
            and not self._reader_task.done()
        ):
            return

        _LOGGER.debug("Not connected, connecting to %s", self.uri)
        await self.close()
        
        try:
            await self.connect()
            if not await self.login():
                result = self.last_login_result
                if result in LOGIN_BAD_CREDENTIALS:
                    raise ReiriInvalidCredentialsError(f"Credentials rejected ({result})")
                raise ReiriAuthError(f"Login refused ({result})")
        except (ReiriConnectionError, ReiriAuthError) as e:
            _LOGGER.debug("Connecting failed: %s", e)
            await self.close()
            raise
        except Exception as e:
            _LOGGER.error(f"Reconnection failed with unexpected error: {e}")
            await self.close()
            raise ReiriConnectionError(f"Reconnection failed: {e}") from e

    async def _read_loop(self, websocket):
        """Read every frame: apply pushes, hand replies to the waiting request."""
        error = ReiriConnectionError("Connection closed")
        try:
            while True:
                raw = await websocket.recv()
                try:
                    self._handle_frame(raw)
                except Exception:
                    _LOGGER.debug("Ignoring unreadable message", exc_info=True)
        except ConnectionClosed as e:
            _LOGGER.debug("Connection closed by controller: %s", e)
            error = e
        finally:
            if self._pending and not self._pending[1].done():
                self._pending[1].set_exception(error)

    def _handle_frame(self, raw):
        """Process one ``[param1, param2, [command, payload]]`` message."""
        data = json.loads(raw)
        if not (
            isinstance(data, list) and len(data) > 2 and isinstance(data[2], list) and data[2]
        ):
            return
        command = data[2][0]
        payload = self._payload(data)
        if data[0] == "enc" and isinstance(payload, str):
            payload = json.loads(self._decrypt(payload))

        if command == "cos":
            self._apply_push(payload)
        elif self._pending and self._pending[0] == command and not self._pending[1].done():
            # Set the baseline here, not in the waiting task, so that pushes
            # arriving right behind the list are applied on top of it.
            if command == "mplist" and self._is_point_list(payload):
                self.points = payload
            self._pending[1].set_result(payload)

    @staticmethod
    def _is_point_list(payload):
        return isinstance(payload, dict) and all(isinstance(v, dict) for v in payload.values())

    def _apply_push(self, payload):
        """Merge a ``{point_id: {field: value}}`` delta into the known state."""
        if not isinstance(payload, dict):
            return
        points = dict(self.points)
        for point_id, delta in payload.items():
            # Unknown points are left for the next full list.
            if point_id in points and isinstance(delta, dict):
                points[point_id] = {**points[point_id], **delta}
        if points != self.points:
            self.points = points
            if self._push_callback:
                self._push_callback(points)

    async def _send_request(self, command, payload=None):
        """Send one request and wait for its reply. The caller holds the lock."""
        body = [command]
        if payload is not None:
            # Compact JSON without touching spaces inside values
            body.append(self._encrypt(json.dumps(payload, separators=(",", ":"))))
        future = asyncio.get_running_loop().create_future()
        self._pending = (command, future)
        try:
            async with asyncio.timeout(self.timeout):
                await self.websocket.send(json.dumps(["enc", None, body]))
                return await future
        except asyncio.TimeoutError:
            # A late reply could be mistaken for the next one; start afresh.
            await self.close()
            raise ReiriConnectionError(f"Timeout waiting for {command} reply") from None
        finally:
            self._pending = None

    async def _request(self, command, payload=None):
        """Send a request, reconnecting and retrying once if the link dropped."""
        async with self._lock:
            await self.ensure_connected()
            try:
                return await self._send_request(command, payload)
            except (ConnectionClosed, BrokenPipeError):
                _LOGGER.debug("Connection closed during %s. Retrying...", command)
            await self.close()
            await self.ensure_connected()
            try:
                return await self._send_request(command, payload)
            except (ConnectionClosed, BrokenPipeError) as e:
                await self.close()
                raise ReiriConnectionError(f"Connection closed during {command}") from e

    async def get_point_list(self):
        """Fetch the full state of every unit: ``{point_id: point_data}``."""
        reply = await self._request("mplist")
        if not self._is_point_list(reply):
            raise ReiriCommandError(f"Unexpected point list reply: {reply}")
        return self.points

    async def operate(self, command):
        """Send a command, e.g. ``{"dtatcp1:1-00004": {"stat": "on"}}``."""
        _LOGGER.debug("Sending command: %s", command)
        reply = await self._request("op", command)
        _LOGGER.debug("Operate response: %s", reply)
        if isinstance(reply, dict) and reply.get("result", LOGIN_OK) != LOGIN_OK:
            raise ReiriCommandError(f"Controller refused the command ({reply['result']})")
        return reply

    def _encrypt(self, plaintext):
        """Encrypt data using AES-128-CBC."""
        cipher = Cipher(algorithms.AES(self.common_key), modes.CBC(self.iv), backend=default_backend())
        encryptor = cipher.encryptor()
        padder = sym_padding.PKCS7(128).padder()
        padded_data = padder.update(plaintext.encode('utf-8')) + padder.finalize()
        ciphertext = encryptor.update(padded_data) + encryptor.finalize()
        return ciphertext.hex()

    def _decrypt(self, hex_ciphertext):
        """Decrypt data using AES-128-CBC."""
        ciphertext = bytes.fromhex(hex_ciphertext)
        cipher = Cipher(algorithms.AES(self.common_key), modes.CBC(self.iv), backend=default_backend())
        decryptor = cipher.decryptor()
        padded_data = decryptor.update(ciphertext) + decryptor.finalize()
        unpadder = sym_padding.PKCS7(128).unpadder()
        plaintext = unpadder.update(padded_data) + unpadder.finalize()
        return plaintext.decode('utf-8')

    async def close(self):
        """Close the connection and stop the reader."""
        reader, self._reader_task = self._reader_task, None
        websocket, self.websocket = self.websocket, None
        if reader:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
        if websocket:
            try:
                await websocket.close()
                _LOGGER.debug("Websocket connection closed")
            except Exception:
                pass
