"""Studio Lock with Phone link on 127.0.0.1 only, so that a test opens nothing to the network."""
import os
import socket
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studiolock import __main__, phone_server  # noqa: E402

phone_server.EVERYWHERE = ((socket.AF_INET, "127.0.0.1"),)
if __name__ == "__main__":
    __main__.start()
