"""Decode OCP.1 (AES70 over UDP) messages in a pcap file. Usage: python decode_pcap.py file.pcap"""
import struct
import sys

from aes70.ocp1.decode_message import decode_message


def packets(path):
    data = open(path, "rb").read()
    magic = struct.unpack("<I", data[:4])[0]
    endian = "<" if magic in (0xA1B2C3D4, 0xA1B23C4D) else ">"
    linktype = struct.unpack(endian + "I", data[20:24])[0]
    pos = 24
    t0 = None
    while pos + 16 <= len(data):
        sec, usec, incl, _ = struct.unpack(endian + "IIII", data[pos:pos + 16])
        pkt = data[pos + 16:pos + 16 + incl]
        pos += 16 + incl
        off = {0: 4, 1: 14, 12: 0, 101: 0}.get(linktype, 14)  # NULL/loopback, Ethernet, raw
        ip = pkt[off:]
        ihl = (ip[0] & 0x0F) * 4
        src, dst = ".".join(map(str, ip[12:16])), ".".join(map(str, ip[16:20]))
        udp = ip[ihl:]
        sport, dport = struct.unpack("!HH", udp[:4])
        t = sec + usec / 1e6
        t0 = t0 if t0 is not None else t
        yield t - t0, f"{src}:{sport}", f"{dst}:{dport}", udp[8:]


def describe(pdu):
    d = {k: v for k, v in vars(pdu).items() if not k.startswith("_")}
    params = d.pop("parameters", None)
    raw = getattr(params, "data", params)
    if isinstance(raw, (bytes, bytearray)):
        d["params_hex"] = bytes(raw).hex()
    elif params is not None:
        d["params"] = params
    return f"{type(pdu).__name__} {d}"


for t, src, dst, payload in packets(sys.argv[1]):
    out = []
    try:
        decode_message(bytearray(payload), 0, out)
        msgs = "; ".join(describe(p) for p in out)
    except Exception as e:
        msgs = f"<decode error {e!r}> {payload.hex()}"
    print(f"{t:7.3f} {src:>21} -> {dst:<21} {msgs}")
