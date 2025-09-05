# client.py
import threading
import socket
import struct
import time
from torrent import Torrent
from tracker import TrackerHTTP, TrackerUDP
from peer import PeerConnection
from pieces import PiecesManager
from utils import make_peer_id, recv_n

class SimpleClient:
    def __init__(self, torrent_path, port=6881, outdir='downloads', max_peers=50):
        # Initialize client with torrent file and settings
        self.torrent = Torrent(torrent_path)
        self.port = port
        self.outdir = outdir
        self.peer_id = make_peer_id()
        self.max_peers = max_peers
        self.peers = []
        self.pieces_mgr = PiecesManager(self.torrent, outdir)
        self.trackers = []
        if self.torrent.announce:
            self.trackers.append(self.torrent.announce)
        self.trackers += self.torrent.announce_list
        self.trackers = [t for t in self.trackers if t]
        self.peer_connections = []  # store active PeerConnection objects
        self.listener_socket = None  # TCP listener socket
        self.running = True  # flag to stop threads

    def _announce_all(self):
        # Contact all trackers and collect peer list
        found = []
        for t in self.trackers:
            try:
                if isinstance(t, bytes):
                    tstr = t.decode('utf-8')
                else:
                    tstr = t
                if tstr.startswith('udp:'):
                    tr = TrackerUDP(tstr, self.torrent.info_hash, self.peer_id, self.port, self.torrent.length)
                    f = tr.announce() or []
                    found += f
                elif tstr.startswith('http:') or tstr.startswith('https:'):
                    tr = TrackerHTTP(tstr, self.torrent.info_hash, self.peer_id, self.port, self.torrent.length)
                    f = tr.announce() or []
                    found += f
            except Exception as e:
                print(f"🌐 Tracker {t}\n---\n🚫 Error: {e}\n", flush=True)
        # remove duplicates and invalid peers
        seen = set()
        clean = []
        for ip, p in found:
            if (ip, p) not in seen and ip != '0.0.0.0':
                seen.add((ip, p))
                clean.append((ip, p))
        return clean

    def _cleanup(self):
        """Cleanup resources when stopping client"""
        print("🧹 Cleaning up resources...\n---", flush=True)
        self.running = False
        # Close peer connections
        for pc in self.peer_connections:
            if pc.alive:
                pc.alive = False
                if pc.sock:
                    try:
                        pc.sock.close()
                    except Exception:
                        pass
        self.peer_connections.clear()
        # Close listener socket
        if self.listener_socket:
            try:
                self.listener_socket.close()
            except Exception:
                pass
        print("✅ All resources cleaned up\n", flush=True)

    def start(self):
        # Start download process
        print(f"📡 Starting Torrent Download\n===\n📄 Name: {self.torrent.name}\n📏 Total Size: {self.torrent.length} bytes\n", flush=True)
        
        def reporter():
            # Periodically print download progress
            while not self.pieces_mgr.done.wait(timeout=5) and self.running:
                s = self.pieces_mgr.missing_pieces_summary(max_pieces=10)
                print(f"📊 Progress Report\n---\n📈 {s['percent']:.2f}% complete | {s['missing_count']} pieces missing\n", flush=True)
                for idx, ranges in s['missing_examples']:
                    rng_str = ', '.join(f"{b}:{l}" for b, l in ranges) if ranges else "full"
                    print(f"   🧩 Piece {idx}: missing ranges -> {rng_str}", flush=True)
                if s['more_missing']:
                    print(f"   ... and {s['more_missing']} more pieces missing", flush=True)
                print("---", flush=True)
        threading.Thread(target=reporter, daemon=True).start()

        def reaper():
            # Remove stale reservations periodically
            while not self.pieces_mgr.done.is_set() and self.running:
                time.sleep(3)
                self.pieces_mgr.reap_stale_reservations()
        threading.Thread(target=reaper, daemon=True).start()

        def reannouncer():
            # Re-announce to trackers to find new peers
            while not self.pieces_mgr.done.is_set() and self.running:
                time.sleep(30)
                new = self._announce_all()
                existing = set(self.peers)
                for ip, p in new:
                    if (ip, p) not in existing and len(self.peers) < self.max_peers:
                        self.peers.append((ip, p))
                        pc = PeerConnection(ip, p, self.torrent.info_hash, self.peer_id, self.pieces_mgr)
                        self.peer_connections.append(pc)
                        pc.start()
                self.peers = self.peers[:self.max_peers]
        threading.Thread(target=reannouncer, daemon=True).start()

        # Initial announce to trackers
        peers = self._announce_all()
        self.peers = peers[:self.max_peers]
        print(f"🔍 Discovered Peers\n---\n👥 Found {len(self.peers)} peers\n", flush=True)
        
        # Start listener for incoming peers
        threading.Thread(target=self._listener, daemon=True).start()
        
        # Connect to peers
        for ip, p in self.peers:
            pc = PeerConnection(ip, p, self.torrent.info_hash, self.peer_id, self.pieces_mgr)
            self.peer_connections.append(pc)
            pc.start()
        try:
            # Wait until all pieces are downloaded
            self.pieces_mgr.done.wait()
            print(f"🎉 Download Complete!\n===\n📄 File: {self.torrent.name}\n📂 Saved in: {self.outdir}\n", flush=True)
            self._cleanup()
            return
        except KeyboardInterrupt:
            # Handle manual stop
            s = self.pieces_mgr.missing_pieces_summary(max_pieces=10)
            print(f"🚨 Download Interrupted\n===\n📈 Progress: {s['percent']:.2f}% complete\n📉 {s['missing_count']} pieces remaining\n⚠️ Stopping client...\n", flush=True)
            self._cleanup()
            return

    def _listener(self):
        # Listen for incoming peer connections
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener_socket = s
        try:
            s.bind(('', self.port))
            s.listen(5)
            print(f"👂 Listening for Peers\n---\n🌐 Port: {self.port}\n", flush=True)
            while self.running:
                try:
                    conn, addr = s.accept()
                    threading.Thread(target=self._serve_peer, args=(conn, addr), daemon=True).start()
                except Exception:
                    break
        finally:
            s.close()
            self.listener_socket = None

    def _serve_peer(self, conn, addr):
        # Handle incoming peer connection
        try:
            h = recv_n(conn, 68)  # receive handshake
            if not h or len(h) < 68:
                conn.close()
                return
            info_hash = h[28:48]
            if info_hash != self.torrent.info_hash:
                conn.close()
                return
            # send handshake back
            pstr = b'BitTorrent protocol'
            handshake = struct.pack('!B', len(pstr)) + pstr + b'\x00'*8 + self.torrent.info_hash + self.peer_id
            conn.sendall(handshake)
            # handle peer messages
            while self.running:
                header = recv_n(conn, 4)
                if not header:
                    break
                length = struct.unpack('!I', header)[0]
                if length == 0:
                    continue
                payload = recv_n(conn, length)
                if not payload:
                    break
                msg_id = payload[0]
                if msg_id == 2:  # MSG_INTERESTED
                    try:
                        conn.sendall(struct.pack('!IB', 1, 1))  # send MSG_UNCHOKE
                    except Exception:
                        pass
                elif msg_id == 6:  # MSG_REQUEST
                    # peer requests a block of data
                    index = struct.unpack('!I', payload[1:5])[0]
                    begin = struct.unpack('!I', payload[5:9])[0]
                    req_len = struct.unpack('!I', payload[9:13])[0]
                    if not self.pieces_mgr.have[index]:
                        continue
                    piece_data = self._read_piece_bytes(index)
                    if piece_data is None:
                        continue
                    block = piece_data[begin:begin+req_len]
                    msg = struct.pack('!IBI', 9 + len(block), 7, index) + struct.pack('!I', begin) + block
                    try:
                        conn.sendall(msg)  # send data block
                    except Exception:
                        pass
        except Exception:
            pass
        finally:
            conn.close()

    def _read_piece_bytes(self, index):
        # Read raw bytes of a piece from disk
        piece_len = self.torrent.piece_length if index < self.torrent.num_pieces-1 else (self.torrent.length - self.torrent.piece_length*(self.torrent.num_pieces-1))
        offset = index * self.torrent.piece_length
        if self.torrent.single:
            target = os.path.join(self.outdir, self.torrent.name)
            with open(target, 'rb') as f:
                f.seek(offset)
                return f.read(piece_len)
        else:
            base = os.path.join(self.outdir, self.torrent.name)
            remaining = piece_len
            out = bytearray()
            cur_off = offset
            for path, length in self.torrent.files:
                if cur_off >= length:
                    cur_off -= length
                    continue
                full = os.path.join(base, path)
                with open(full, 'rb') as f:
                    f.seek(cur_off)
                    toread = min(remaining, length - cur_off)
                    out.extend(f.read(toread))
                remaining -= toread
                cur_off = 0
                if remaining == 0:
                    break
            return bytes(out)
