def bdecode(data: bytes):
    # Decode bencoded data into Python objects
    def _decode_at(i):
        if data[i:i+1] == b'i':  
            # integer: i<value>e
            j = data.index(b'e', i)
            num = int(data[i+1:j])
            return num, j+1
        elif data[i:i+1] == b'l':
            # list: l<items>e
            i += 1
            lst = []
            while data[i:i+1] != b'e':
                val, i = _decode_at(i)
                lst.append(val)
            return lst, i+1
        elif data[i:i+1] == b'd':
            # dictionary: d<key><value>e
            i += 1
            d = {}
            while data[i:i+1] != b'e':
                key, i = _decode_at(i)
                val, i = _decode_at(i)
                if isinstance(key, bytes):
                    d[key.decode('utf-8')] = val
                else:
                    d[str(key)] = val
            return d, i+1
        elif data[i:i+1].isdigit():
            # string: <len>:<bytes>
            colon = data.index(b':', i)
            length = int(data[i:colon])
            start = colon+1
            s = data[start:start+length]
            return s, start+length
        else:
            # invalid format
            raise ValueError('Invalid bencode at %d' % i)
    val, consumed = _decode_at(0)
    return val

def bencode(x):
    # Encode Python objects into bencoded bytes
    if isinstance(x, int):
        # integer
        return b'i' + str(x).encode() + b'e'
    elif isinstance(x, bytes):
        # raw bytes
        return str(len(x)).encode() + b':' + x
    elif isinstance(x, str):
        # string
        return bencode(x.encode())
    elif isinstance(x, list):
        # list
        return b'l' + b''.join(bencode(i) for i in x) + b'e'
    elif isinstance(x, dict):
        # dictionary (keys must be sorted)
        items = sorted(((k.encode() if isinstance(k, str) else k), v) for k, v in x.items())
        out = b'd'
        for k, v in items:
            out += bencode(k)
            out += bencode(v)
        out += b'e'
        return out
    else:
        raise TypeError('Unsupported type')
