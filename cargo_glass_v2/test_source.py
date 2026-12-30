"""Use small temporary fixtures by default. CARGO_TEST_DATA opts into the original corpus."""
import os
from pathlib import Path
from demo import generate, REC as DEMO

CORPUS = os.getenv('CARGO_TEST_DATA')
REC = '20261119_144849' if CORPUS else DEMO
FIRST = 136 if CORPUS else 0

def source(temp):
    if CORPUS:
        return Path(CORPUS)
    path = Path(temp)/'fixture'
    generate(path,5)
    return path
