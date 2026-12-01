"""Group shots into bursts by contiguous frame numbers.

The camera numbers shots DSC08808, DSC08809, ... Consecutive frame numbers
(with a gap of at most MAX_FRAME_GAP) are treated as one burst/sequence. This
lets the report show "burst N" and rank the best shot inside each burst.
"""
from __future__ import annotations

import os
import re
from typing import Dict, List, Tuple


def frame_number(filename: str) -> int:
    """Extract the numeric frame number from a filename like DSC08808.JPG."""
    m = re.search(r"\d+", os.path.basename(filename))
    if not m:
        return -1
    return int(m.group(0))


def group_bursts(files: List[str], max_gap: int = 2) -> List[List[str]]:
    """Group filenames into bursts based on contiguous frame numbers.

    Returns a list of bursts; each burst is a list of filenames sorted by frame
    number. Files without a parseable frame number are each their own burst.
    """
    # Sort by frame number, keeping unnumbered files at the end.
    def key(f: str) -> Tuple[int, str]:
        fn = frame_number(f)
        return (fn if fn >= 0 else 10**9, f)

    sorted_files = sorted(files, key=lambda f: (os.path.dirname(f), key(f)))
    bursts: List[List[str]] = []
    current: List[str] = []
    last_num: int = -10**9
    last_dir = None
    for f in sorted_files:
        num = frame_number(f)
        if num < 0:
            # No frame number: end any open burst and start a singleton.
            if current:
                bursts.append(current)
                current = []
            bursts.append([f])
            last_num = num
            continue
        folder = os.path.dirname(f)
        if current and folder == last_dir and (num - last_num) <= max_gap:
            current.append(f)
        else:
            if current:
                bursts.append(current)
            current = [f]
        last_num = num
        last_dir = folder
    if current:
        bursts.append(current)
    return bursts


def frame_to_sort_key(files: List[str]) -> Dict[str, int]:
    return {f: frame_number(f) for f in files}
