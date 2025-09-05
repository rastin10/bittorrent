# tracker.py
import socket
import struct
import random
import urllib.parse
import urllib.request
from utils import parse_compact_peers
from bencode import bdecode

class TrackerHTTP:
    def __init__(self, url, info_hash, peer_id, port, left):
        # store info
        self.url = url.decode('utf-8') if isinstance(url, bytes) else url
        self.info_hash = info_hash
        self.peer_id = peer_id
        self.port = port
        self.left = left

    def announce(self):
        # prepare query params
        params = {
            'info_hash': self.info_hash,
            'peer_id': self.peer_id,
            'port': str(self.port).encode('utf-8'),
            'uploaded': b'0',
            'downloaded': b'0',
            'left': str(self.left).encode('utf-8'),
            'compact': b'1',
            'event': b'started'
        }

        # encode URL
        q = []
        for k, v in params.items():
            if isinstance(v, bytes):
                val = urllib.parse.quote_from_bytes(v)
            else:
                val = urllib.parse.quote(str(v))
            q.append(f"{k}={val}")
        qs = '&'.join(q)
        url = self.url + ('&' if '?' in self.url else '?') + qs

        # HTTP request
        try:
            with urllib.request.urlopen(url, timeout=10) as resp:
                data = resp.read()
                d = bdecode(data)
                peers = d.get('peers')
                if isinstance(peers, bytes):
                    peers = parse_compact_peers(peers)
                print(f"🌐 HTTP Tracker {self.url}\n---\n✅ Returned {len(peers)} peers\n", flush=True)
                return peers if peers else []
        except Exception as e:
            print(f"🌐 HTTP Tracker {self.url}\n---\n🚫 Error: {e}\n", flush=True)
            return []

class TrackerUDP:
    UDP_PROTOCOL_ID = 0x41727101980

    def __init__(self, url, info_hash, peer_id, port, left):
        # store info
        self.url = url
        self.info_hash = info_hash
        self.peer_id = peer_id
        self.port = port
        self.left = left
        urlp = urllib.parse.urlparse(self.url)
        self.host = urlp.hostname
        self.portnum = urlp.port or 80

    def announce(self):
        # create UDP socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(5)
        try:
            # connect handshake
            transaction_id = random.getrandbits(32)
            packet = struct.pack('!QII', TrackerUDP.UDP_PROTOCOL_ID, 0, transaction_id)
            s.sendto(packet, (self.host, self.portnum))
            data, _ = s.recvfrom(1024)
            if len(data) < 16:
                print(f"🌐 UDP Tracker {self.url}\n---\n⚠️ Handshake failed: short reply\n", flush=True)
                return []
            action, tx = struct.unpack('!II', data[:8])
            if action != 0 or tx != transaction_id:
                print(f"🌐 UDP Tracker {self.url}\n---\n🚫 Handshake failed: mismatch\n", flush=True)
                return []
            conn_id = struct.unpack('!Q', data[8:16])[0]

            # announce packet
            transaction_id = random.getrandbits(32)
            ip = 0
            key = random.getrandbits(32)
            event = 2
            downloaded = 0
            uploaded = 0
            left = self.left
            port = self.port
            num_want = -1
            payload = struct.pack('!QII20s20sQQQIIIiH',
                                 conn_id,
                                 1,
                                 transaction_id,
                                 self.info_hash,
                                 self.peer_id,
                                 downloaded,
                                 left,
                                 uploaded,
                                 event,
                                 ip,
                                 key,
                                 num_want,
                                 port)
            s.sendto(payload, (self.host, self.portnum))

            # receive peers
            data, _ = s.recvfrom(4096)
            if len(data) < 20:
                print(f"🌐 UDP Tracker {self.url}\n---\n⚠️ Announce failed: short reply\n", flush=True)
                return []
            action, tx, interval, leechers, seeders = struct.unpack('!IIIII', data[:20])
            peers_bin = data[20:]
            peers = parse_compact_peers(peers_bin)
            print(f"🌐 UDP Tracker {self.url}\n---\n✅ Returned {len(peers)} peers\n", flush=True)
            return peers
        except Exception as e:
            print(f"🌐 UDP Tracker {self.url}\n---\n🚫 Error: {e}\n", flush=True)
            return []
        finally:
            s.close()  # cleanup
