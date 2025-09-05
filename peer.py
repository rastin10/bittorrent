# peer.py
import socket
import struct
import threading
import time
from utils import recv_n, bitfield_bytes_to_set

# Message IDs (BitTorrent protocol)
MSG_CHOKE = 0
MSG_UNCHOKE = 1
MSG_INTERESTED = 2
MSG_NOT_INTERESTED = 3
MSG_HAVE = 4
MSG_BITFIELD = 5
MSG_REQUEST = 6
MSG_PIECE = 7
MSG_CANCEL = 8

class PeerConnection(threading.Thread):
    def __init__(self, ip, port, info_hash, peer_id, pieces_mgr, am_choking=False, max_outstanding=5):
        super().__init__(daemon=True)
        # Peer details
        self.ip = ip
        self.port = port
        self.info_hash = info_hash
        self.peer_id = peer_id
        self.sock = None
        self.alive = True
        self.pieces_mgr = pieces_mgr
        self.peer_choking = True
        self.am_choking = am_choking
        self.request_thread = None
        self.duplicate_count = 0
        self.outstanding = set()       # outstanding requests
        self.max_outstanding = max_outstanding

    def run(self):
        try:
            # Connect to peer
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.sock.settimeout(10)
            self.sock.connect((self.ip, self.port))
            self.sock.settimeout(5)

            # Handshake
            pstr = b'BitTorrent protocol'
            handshake = struct.pack('!B', len(pstr)) + pstr + b'\x00'*8 + self.info_hash + self.peer_id
            self.sock.sendall(handshake)
            resp = recv_n(self.sock, 68)
            if not resp or len(resp) < 68:
                print(f"🤝 Peer {self.ip}:{self.port}\n---\n🚫 Handshake failed\n", flush=True)
                return
            if resp[28:48] != self.info_hash:
                print(f"🤝 Peer {self.ip}:{self.port}\n---\n🚫 Info hash mismatch\n", flush=True)
                return

            # Tell peer we are interested
            self.send_interested()

            # Message loop
            while self.alive and not self.pieces_mgr.complete():
                header = recv_n(self.sock, 4)
                if not header:
                    break
                length = struct.unpack('!I', header)[0]
                if length == 0:
                    continue
                payload = recv_n(self.sock, length)
                if not payload:
                    break
                msg_id = payload[0]

                if msg_id == MSG_UNCHOKE:      # peer unchoked us
                    self.peer_choking = False
                    if not self.request_thread or not self.request_thread.is_alive():
                        self.request_thread = threading.Thread(target=self.request_loop, daemon=True)
                        self.request_thread.start()
                elif msg_id == MSG_CHOKE:      # peer choked us
                    self.peer_choking = True
                elif msg_id == MSG_HAVE:       # peer has a piece
                    idx = struct.unpack('!I', payload[1:5])[0]
                    self.pieces_mgr.peer_has_piece(idx, (self.ip, self.port))
                elif msg_id == MSG_BITFIELD:   # peer sent bitfield
                    bf = payload[1:]
                    have_set = bitfield_bytes_to_set(bf, self.pieces_mgr.num_pieces)
                    self.pieces_mgr.add_peer_bitfield((self.ip, self.port), have_set)
                elif msg_id == MSG_PIECE:      # received a piece block
                    idx = struct.unpack('!I', payload[1:5])[0]
                    begin = struct.unpack('!I', payload[5:9])[0]
                    block = payload[9:]
                    newly = self.pieces_mgr.add_block(idx, begin, block)
                    if newly == 0:
                        self.duplicate_count += 1
                        if self.duplicate_count > 16:
                            print(f"🤝 Peer {self.ip}:{self.port}\n---\n⚠️ Too many duplicate blocks, closing connection\n", flush=True)
                            break
                    else:
                        self.duplicate_count = 0
                    self._clear_outstanding(idx, begin, len(block))
        except Exception:
            pass
        finally:
            # Cleanup
            try:
                self.pieces_mgr.remove_peer((self.ip, self.port))
            except Exception:
                pass
            if self.sock:
                try:
                    self.sock.close()
                except Exception:
                    pass

    def _clear_outstanding(self, index, begin, length):
        # Remove fulfilled requests from outstanding set
        to_remove = set()
        for req in list(self.outstanding):
            if req[0] == index:
                rbegin = req[1]
                rlen = req[2]
                rend = rbegin + rlen
                if not (begin + length <= rbegin or begin >= rend):
                    to_remove.add(req)
        for r in to_remove:
            try:
                self.outstanding.remove(r)
            except KeyError:
                pass

    def send_interested(self):
        # Send "interested" message
        try:
            msg = struct.pack('!IB', 1, MSG_INTERESTED)
            self.sock.sendall(msg)
        except Exception:
            pass

    def request_loop(self):
        # Loop to request blocks from peer
        while not self.pieces_mgr.complete() and self.alive:
            if self.peer_choking:  # wait until unchoked
                time.sleep(0.5)
                continue
            if len(self.outstanding) >= self.max_outstanding:
                time.sleep(0.01)
                continue
            want = self.pieces_mgr.next_request_and_reserve(prefer_peer=(self.ip, self.port))
            if not want:
                time.sleep(0.2)
                continue
            index, begin, length = want
            self.outstanding.add((index, begin, length))
            msg = struct.pack('!IBIII', 13, MSG_REQUEST, index, begin, length)
            try:
                self.sock.sendall(msg)  # send request
            except Exception:
                break
            time.sleep(0.01)
