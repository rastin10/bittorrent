# utils.py
import socket
import struct
import random

def parse_compact_peers(peers_bin: bytes):
    # parse 6-byte peer entries
    peers = []
    for i in range(0, len(peers_bin), 6):
        chunk = peers_bin[i:i+6]
        if len(chunk) < 6:
            break
        ip = socket.inet_ntoa(chunk[0:4])
        port = struct.unpack('!H', chunk[4:6])[0]
        peers.append((ip, port))
    return peers

def make_peer_id():
    # generate random peer ID
    return b'-PC0001-' + ''.join(random.choice('0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ') for _ in range(12)).encode('utf-8')

def bitfield_bytes_to_set(bts, num_pieces):
    # convert bitfield bytes -> set of indices
    have = set()
    for i in range(num_pieces):
        byte_idx = i // 8
        bit_idx = 7 - (i % 8)
        if byte_idx < len(bts) and (bts[byte_idx] & (1 << bit_idx)):
            have.add(i)
    return have

def recv_n(sock, n):
    # receive exactly n bytes or None
    data = b''
    try:
        while len(data) < n:
            more = sock.recv(n - len(data))
            if not more:
                return None
            data += more
    except socket.timeout:
        return None
    return data
