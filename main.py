# main.py
import argparse
from client import SimpleClient

def main():
    # Setup CLI arguments
    parser = argparse.ArgumentParser(description='Simple CLI BitTorrent client (educational) - aggressive re-requesting')
    parser.add_argument('torrent', help='Path to .torrent file')
    parser.add_argument('--port', type=int, default=6881, help='Listening port')
    parser.add_argument('--outdir', default='downloads', help='Output folder')
    parser.add_argument('--max-peers', type=int, default=50, help='Max peers from trackers')
    
    # Parse arguments
    args = parser.parse_args()
    
    # Create and start client
    client = SimpleClient(args.torrent, port=args.port, outdir=args.outdir, max_peers=args.max_peers)
    client.start()

if __name__ == '__main__':
    # Entry point
    main()
