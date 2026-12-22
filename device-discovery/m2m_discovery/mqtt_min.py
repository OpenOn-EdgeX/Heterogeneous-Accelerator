"""Minimal MQTT 3.1.1 client on the standard library only (runs on Python 3.8 devices
that have neither paho nor the mosquitto tools). QoS 0/1, retain, Last Will, user/password.
Single-threaded by design: one Client belongs to one thread (it reads and writes a bare socket
with no lock). Call poll() regularly; it also keeps the connection alive."""
import socket
import struct
import time


class MQTTError(Exception):
    pass


CONNACK_REASON = {1: "unacceptable protocol version", 2: "client identifier rejected",
                  3: "server unavailable", 4: "bad user name or password", 5: "not authorized"}


def _string(value):
    raw = value if isinstance(value, bytes) else value.encode("utf-8")
    if len(raw) > 65535:
        raise ValueError("MQTT string too long")
    return struct.pack("!H", len(raw)) + raw


def _remaining_length(n):
    if n > 268435455:
        raise ValueError("MQTT packet too large")
    out = bytearray()
    while True:
        byte, n = n % 128, n // 128
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def packet(first_byte, body):
    return bytes([first_byte]) + _remaining_length(len(body)) + body


def connect_packet(client_id, keepalive=30, username=None, password=None, will=None):
    """will: (topic, payload bytes, qos, retain) or None."""
    flags = 0x02  # clean session
    payload = _string(client_id)
    if will:
        topic, message, qos, retain = will
        flags |= 0x04 | (qos << 3) | (0x20 if retain else 0)
        payload += _string(topic) + _string(message)
    if username is not None:
        flags |= 0x80
        payload += _string(username)
        if password is not None:
            flags |= 0x40
            payload += _string(password)
    return packet(0x10, _string("MQTT") + bytes([4, flags]) + struct.pack("!H", keepalive) + payload)


def topic_matches(pattern, topic):
    p, t = pattern.split("/"), topic.split("/")
    for i, part in enumerate(p):
        if part == "#":
            return True
        if i >= len(t) or (part != "+" and part != t[i]):
            return False
    return len(p) == len(t)


class Client:
    def __init__(self, host, port, client_id, username=None, password=None, will=None,
                 keepalive=30, timeout=10):
        self.keepalive = keepalive
        self.timeout = timeout
        self._buffer = b""
        self._inbox = []
        self._packet_id = 0
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.local_address = self.sock.getsockname()[0]
        self._send(connect_packet(client_id, keepalive, username, password, will))
        kind, _, body = self._read_packet(time.monotonic() + timeout)
        if kind != 2 or len(body) != 2:
            raise MQTTError("expected CONNACK")
        if body[1]:
            raise MQTTError("connection refused: " + CONNACK_REASON.get(body[1], str(body[1])))

    # -- wire ---------------------------------------------------------------
    def _send(self, data):
        self.sock.settimeout(self.timeout)
        self.sock.sendall(data)
        self._last_sent = time.monotonic()

    def _fill(self, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        self.sock.settimeout(remaining)
        try:
            chunk = self.sock.recv(65536)
        except socket.timeout:
            return False
        if not chunk:
            raise MQTTError("connection closed by broker")
        self._buffer += chunk
        return True

    def _parse(self):
        """One complete packet from the buffer, or None."""
        buf = self._buffer
        if len(buf) < 2:
            return None
        length, shift, i = 0, 0, 1
        while True:
            if i >= len(buf):
                return None
            byte = buf[i]
            length |= (byte & 0x7F) << shift
            i += 1
            if not byte & 0x80:
                break
            shift += 7
            if shift > 21:
                raise MQTTError("malformed remaining length")
        if len(buf) < i + length:
            return None
        self._buffer = buf[i + length:]
        return buf[0] >> 4, buf[0] & 0x0F, buf[i:i + length]

    def _read_packet(self, deadline):
        while True:
            parsed = self._parse()
            if parsed:
                return parsed
            if not self._fill(deadline):
                raise MQTTError("timed out waiting for broker")

    def _dispatch(self, kind, flags, body):
        """Handle an incoming PUBLISH/PINGRESP; return other packets to the caller."""
        if kind == 3:
            qos = (flags >> 1) & 3
            n = struct.unpack("!H", body[:2])[0]
            topic = body[2:2 + n].decode("utf-8")
            rest = body[2 + n:]
            if qos:
                self._send(packet(0x40, rest[:2]))
                rest = rest[2:]
            self._inbox.append((topic, rest, bool(flags & 1)))
            return None
        if kind == 13:
            return None
        return kind, flags, body

    def _await(self, wanted, packet_id):
        deadline = time.monotonic() + self.timeout
        while True:
            other = self._dispatch(*self._read_packet(deadline))
            if other and other[0] == wanted and other[2][:2] == packet_id:
                return other[2]

    def _next_id(self):
        self._packet_id = self._packet_id % 65535 + 1
        return struct.pack("!H", self._packet_id)

    # -- API ----------------------------------------------------------------
    def publish(self, topic, payload, qos=1, retain=False):
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        head = 0x30 | (qos << 1) | (1 if retain else 0)
        if qos:
            pid = self._next_id()
            self._send(packet(head, _string(topic) + pid + payload))
            self._await(4, pid)
        else:
            self._send(packet(head, _string(topic) + payload))

    def subscribe(self, topics, qos=1):
        pid = self._next_id()
        body = pid + b"".join(_string(t) + bytes([qos]) for t in topics)
        self._send(packet(0x82, body))
        granted = self._await(9, pid)[2:]
        if any(code == 0x80 for code in granted):
            raise MQTTError("subscription refused by broker")

    def poll(self, timeout=1.0):
        """Wait up to timeout for traffic; return [(topic, payload bytes, retained)]."""
        deadline = time.monotonic() + timeout
        while not self._inbox:
            parsed = self._parse()
            if parsed:
                self._dispatch(*parsed)
                continue
            if not self._fill(deadline):
                break
        if time.monotonic() - self._last_sent > self.keepalive / 2.0:
            self._send(packet(0xC0, b""))
        messages, self._inbox = self._inbox, []
        return messages

    def disconnect(self):
        """Clean close: the broker discards the Last Will."""
        try:
            self._send(packet(0xE0, b""))
        finally:
            self.sock.close()

    def abort(self):
        """Drop the TCP connection without DISCONNECT: the broker publishes the Last Will."""
        self.sock.close()
