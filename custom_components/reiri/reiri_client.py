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
            _LOGGER.error(f"Failed to connect to {self.uri}: {e}")
            await self.close()
            raise ReiriConnectionError(f"Connection failed: {e}") from e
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
                            _LOGGER.debug("Handshake successful, common key received")
                            break
        except asyncio.TimeoutError:
            _LOGGER.error("Handshake timed out")
            raise ReiriAuthError("Handshake timed out")
        except Exception as e:
            _LOGGER.error(f"Handshake failed: {e}")
            raise ReiriAuthError(f"Handshake failed: {e}") from e

    async def _recv_command(self, expected):
        """Wait for the next message whose command matches ``expected``.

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
        if self.websocket and self._is_websocket_open():
            return

        _LOGGER.info("Connection lost or not established. Reconnecting...")
        await self.close()
        
        try:
            await self.connect()
            if not await self.login():
                 await self.close()
                 raise ReiriAuthError("Login failed during reconnection")
        except (ReiriConnectionError, ReiriAuthError) as e:
            _LOGGER.error(f"Reconnection failed: {e}")
            await self.close()
            raise
        except Exception as e:
            _LOGGER.error(f"Reconnection failed with unexpected error: {e}")
            await self.close()
            raise ReiriConnectionError(f"Reconnection failed: {e}") from e

    async def get_point_list(self):
        """Get the list of points (devices)."""
        async with self._lock:
            try:
                await self.ensure_connected()
                return await self._get_point_list_internal()
            except (ConnectionClosed, BrokenPipeError):
                _LOGGER.debug("Connection closed during get_point_list. Retrying...")
                # Force close and retry once
                await self.close()
                await self.ensure_connected()
                return await self._get_point_list_internal()

    async def _get_point_list_internal(self):
        msg = ["enc", None, ["mplist"]]
        await self.websocket.send(json.dumps(msg))
        
        try:
            data = await self._recv_command("mplist")
            if data[0] == "enc":
                return json.loads(self._decrypt(self._payload(data)))
            return None
        except asyncio.TimeoutError:
            _LOGGER.debug("Timeout waiting for point list")
            # A late reply could be mistaken for the next one; start afresh.
            await self.close()
            raise ReiriConnectionError("Timeout waiting for point list")

    async def operate(self, command):
        """Send an operation command."""
        async with self._lock:
            try:
                await self.ensure_connected()
                return await self._operate_internal(command)
            except (ConnectionClosed, BrokenPipeError):
                _LOGGER.debug("Connection closed during operate. Retrying...")
                # Force close and retry once
                await self.close()
                await self.ensure_connected()
                return await self._operate_internal(command)

    async def _operate_internal(self, command):
        # command example: {"dtatcp1:1-00004": {"stat": "on"}}
        cmd_str = json.dumps(command, separators=(",", ":"))
        _LOGGER.debug(f"Sending command: {cmd_str}")
        encrypted = self._encrypt(cmd_str)
        msg = ["enc", None, ["op", encrypted]]
        await self.websocket.send(json.dumps(msg))
        
        # Wait for response
        try:
            data = await self._recv_command("op")
            if data[0] == "enc":
                decrypted = self._decrypt(self._payload(data))
                _LOGGER.debug("Operate response: %s", decrypted)
                return json.loads(decrypted)
            return None
        except asyncio.TimeoutError:
            _LOGGER.debug("Timeout waiting for operation response")
            await self.close()
            raise ReiriConnectionError("Timeout waiting for operation response")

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
        """Close the connection."""
        if self.websocket:
            try:
                await self.websocket.close()
                _LOGGER.info("Websocket connection closed")
            except Exception:
                pass
            self.websocket = None
