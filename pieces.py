# pieces.py
import os
import threading
import time
import hashlib
from torrent import Torrent

class PiecesManager:
    RESERVATION_TIMEOUT = 10.0  # timeout (s)

    def __init__(self, torrent: Torrent, outdir):
        # torrent info
        self.torrent = torrent
        self.outdir = outdir
        self.piece_length = torrent.piece_length
        self.num_pieces = torrent.num_pieces
        self.total_length = torrent.length

        # state tracking
        self.have = [False]*self.num_pieces
        self.buffers = []
        self.got_maps = []
        self.requested_maps = []
        self.received_counts = [0]*self.num_pieces
        self.lock = threading.Lock()
        self.done = threading.Event()
        self.piece_peers = [set() for _ in range(self.num_pieces)]

        # prepare files + buffers
        self._prepare_files()
        for i in range(self.num_pieces):
            plen = self.piece_length if i < self.num_pieces-1 else (self.total_length - self.piece_length*(self.num_pieces-1))
            self.buffers.append(bytearray(plen))
            self.got_maps.append(bytearray(plen))
            self.requested_maps.append([0.0]*plen)

    def _prepare_files(self):
        # create files on disk
        base = os.path.join(self.outdir, self.torrent.name)
        if self.torrent.single:
            os.makedirs(self.outdir, exist_ok=True)
            fpath = base
            dirp = os.path.dirname(fpath)
            if dirp:
                os.makedirs(dirp, exist_ok=True)
            with open(fpath, 'wb') as f:
                f.truncate(self.torrent.length)
        else:
            for path, length in self.torrent.files:
                full = os.path.join(self.outdir, self.torrent.name, path)
                d = os.path.dirname(full)
                if d:
                    os.makedirs(d, exist_ok=True)
                with open(full, 'wb') as f:
                    f.truncate(length)

    def add_block(self, index, begin, block_data):
        # add received block
        with self.lock:
            if self.have[index]:
                return 0
            buf = self.buffers[index]
            got = self.got_maps[index]
            req = self.requested_maps[index]
            piece_len = len(buf)

            if begin >= piece_len:
                return 0

            end = min(begin + len(block_data), piece_len)
            newly_received = 0
            buf[begin:end] = block_data[:end-begin]

            # mark bytes
            for i in range(begin, end):
                if got[i] == 0:
                    got[i] = 1
                    newly_received += 1
                if req[i] != 0.0:
                    req[i] = 0.0

            if newly_received:
                self.received_counts[index] += newly_received

            # check full piece
            if self.received_counts[index] >= piece_len:
                sha = hashlib.sha1(bytes(buf)).digest()
                if sha == self.torrent.piece_hashes[index]:
                    print(f"📥 Piece {index}\n---\n✅ Verified successfully\n", flush=True)
                    self._write_piece(index, bytes(buf))
                    self.have[index] = True
                    self.buffers[index] = bytearray()
                    self.got_maps[index] = bytearray()
                    self.requested_maps[index] = []
                    if all(self.have):
                        self.done.set()
                else:
                    # hash mismatch → reset
                    print(f"📥 Piece {index}\n---\n🚫 Hash mismatch, discarding and resetting\n", flush=True)
                    plen = piece_len
                    self.buffers[index] = bytearray(plen)
                    self.got_maps[index] = bytearray(plen)
                    self.requested_maps[index] = [0.0]*plen
                    self.received_counts[index] = 0
                    if self.done.is_set():
                        self.done.clear()
                    return 0
            return newly_received

    def _write_piece(self, index, data: bytes):
        # write to file(s)
        offset = index * self.piece_length
        if self.torrent.single:
            target = os.path.join(self.outdir, self.torrent.name)
            with open(target, 'r+b') as f:
                f.seek(offset)
                f.write(data)
        else:
            base = os.path.join(self.outdir, self.torrent.name)
            remaining = len(data)
            pos = 0
            cur_off = offset
            for path, length in self.torrent.files:
                if cur_off >= length:
                    cur_off -= length
                    continue
                full = os.path.join(base, path)
                write_here = min(remaining, length - cur_off)
                with open(full, 'r+b') as f:
                    f.seek(cur_off)
                    f.write(data[pos:pos+write_here])
                remaining -= write_here
                pos += write_here
                cur_off = 0
                if remaining == 0:
                    break

    def next_request_and_reserve(self, prefer_peer=None):
        # pick next block to request
        now = time.time()
        block_size = 16384
        with self.lock:
            indices = range(self.num_pieces)
            if prefer_peer is not None:
                preferred = [i for i in indices if prefer_peer in self.piece_peers[i] and not self.have[i]]
                search_order = preferred + [i for i in indices if i not in preferred]
            else:
                search_order = indices

            for i in search_order:
                if self.have[i]:
                    continue
                piece_len = self.piece_length if i < self.num_pieces-1 else (self.total_length - self.piece_length*(self.num_pieces-1))
                got = self.got_maps[i]
                req = self.requested_maps[i]
                begin = None
                for j in range(piece_len):
                    if got[j] == 0 and (req[j] == 0.0 or (now - req[j]) > self.RESERVATION_TIMEOUT):
                        begin = j
                        break
                if begin is None:
                    continue
                length = min(block_size, piece_len - begin)
                for k in range(begin, begin+length):
                    req[k] = now
                return (i, begin, length)
            return None

    def peer_has_piece(self, index, peer_key):
        # mark peer has piece
        with self.lock:
            if 0 <= index < self.num_pieces:
                self.piece_peers[index].add(peer_key)

    def add_peer_bitfield(self, peer_key, have_set):
        # add many pieces from bitfield
        with self.lock:
            for idx in have_set:
                if 0 <= idx < self.num_pieces:
                    self.piece_peers[idx].add(peer_key)

    def remove_peer(self, peer_key):
        # remove peer from sets
        with self.lock:
            for s in self.piece_peers:
                s.discard(peer_key)

    def reap_stale_reservations(self, timeout=RESERVATION_TIMEOUT):
        # free old reservations
        now = time.time()
        with self.lock:
            for i in range(self.num_pieces):
                if self.have[i]:
                    continue
                req = self.requested_maps[i]
                for j in range(len(req)):
                    if req[j] != 0.0 and (now - req[j]) > timeout:
                        req[j] = 0.0

    def missing_ranges_for_piece(self, index):
        # return missing ranges in piece
        with self.lock:
            if self.have[index]:
                return []
            got = self.got_maps[index]
            piece_len = len(got)
            ranges = []
            i = 0
            while i < piece_len:
                if got[i] == 0:
                    start = i
                    while i < piece_len and got[i] == 0:
                        i += 1
                    ranges.append((start, i - start))
                else:
                    i += 1
            return ranges

    def missing_pieces_summary(self, max_pieces=20):
        # overall download summary
        with self.lock:
            total_received = sum(self.received_counts)
            percent = (total_received / self.total_length) * 100 if self.total_length else 0.0
            missing_indices = [i for i, have in enumerate(self.have) if not have]

        details = []
        for i in missing_indices[:max_pieces]:
            ranges = self.missing_ranges_for_piece(i)
            short = ranges[:2]
            details.append((i, short))
        more = max(0, len(missing_indices) - max_pieces)
        return {
            'total_received': total_received,
            'total_length': self.total_length,
            'percent': percent,
            'missing_count': len(missing_indices),
            'missing_examples': details,
            'more_missing': more
        }

    def complete(self):
        # all pieces done?
        with self.lock:
            return all(self.have)
