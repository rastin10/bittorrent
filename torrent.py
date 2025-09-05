# torrent.py
import os
import hashlib
from bencode import bencode, bdecode

class Torrent:
    def __init__(self, path):
        # read raw torrent file
        raw = open(path, 'rb').read()
        meta = bdecode(raw)
        if not isinstance(meta, dict):
            raise ValueError('Invalid torrent file')

        # metadata
        self.meta = meta
        self.announce = meta.get('announce')
        self.announce_list = meta.get('announce-list', [])

        # flatten announce-list
        if isinstance(self.announce_list, list):
            flat = []
            for a in self.announce_list:
                if isinstance(a, list):
                    for b in a:
                        flat.append(b)
                else:
                    flat.append(a)
            self.announce_list = flat

        # info dict + hash
        self.info = meta.get('info')
        info_bencoded = bencode(self.info)
        self.info_hash = hashlib.sha1(info_bencoded).digest()

        # pieces info
        self.piece_length = self.info.get('piece length')
        self.pieces = self.info.get('pieces')
        if isinstance(self.pieces, str):
            self.pieces = self.pieces.encode('latin1')
        self.num_pieces = len(self.pieces) // 20
        self.piece_hashes = [self.pieces[i*20:(i+1)*20] for i in range(self.num_pieces)]

        # torrent name
        self.name = self.info.get('name').decode('utf-8') if isinstance(self.info.get('name'), bytes) else self.info.get('name')

        # single or multi-file
        if 'length' in self.info:
            self.single = True
            self.length = self.info.get('length')
            self.files = [(self.name, self.length)]
        else:
            self.single = False
            files = self.info.get('files')
            self.files = []
            total = 0
            for f in files:
                length = f.get('length')
                path_elems = [p.decode('utf-8') if isinstance(p, bytes) else p for p in f.get('path')]
                path = os.path.join(*path_elems)
                self.files.append((path, length))
                total += length
            self.length = total
