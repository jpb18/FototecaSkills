"""Group photos into sequences and near-duplicate clusters.

Two levels of grouping:

  1. **Bursts** — consecutive frame numbers (gap <= max_frame_gap). These are
     the "sequences" the user shoots: the same moment captured over several
     consecutive frames.

  2. **Moments (near-duplicate clusters)** — within a burst, photos whose
     perceptual hashes are close *and* are close in the shot sequence are the
     *same moment* (near-identical shots). The frame-proximity requirement is
     essential for event photography: the stage/background is constant across
     the event, so two different moments (different people) can have close
     perceptual hashes; without the frame check they would be merged. We cluster
     these with complete-linkage agglomerative clustering so that a transitive
     chain (A~B, B~C but not A~C) is NOT merged into one group.

Within each moment the highest-quality photo is the **keeper** (the best of the
sequence). The other photos in the moment are **duplicates** of the keeper.

This directly serves "group similar photos, compare them and identify the best
of each sequence" while staying conservative: only truly near-identical shots
are flagged as duplicates.
"""
from __future__ import annotations

import numpy as np
from typing import Dict, List, Any, Tuple

from . import config as C
from .group import group_bursts, frame_number


def _same_moment(phash_a: bytes, phash_b: bytes,
                 dhash_a: bytes, dhash_b: bytes,
                 frame_a: int, frame_b: int,
                 p_threshold: int, d_threshold: int,
                 max_frame_gap: int) -> bool:
    """Two photos are the same moment when they are close in time AND close in
    perceptual hash.

    The frame-gap check is essential for event photography: the stage/
    background is constant across the whole event, so two *different* moments
    (different people) can have very close perceptual hashes. We only treat two
    photos as the same moment when they are also close in the shot sequence.

    Conservative: require the pHash to be close (primary signal). dHash is an
    additional supporting signal; if pHash is borderline we accept only when the
    dHash is also very close.
    """
    if abs(frame_a - frame_b) > max_frame_gap:
        return False
    from .perceptual import hamming
    p_dist = hamming(phash_a, phash_b)
    if p_dist < p_threshold:
        return True
    # If pHash is borderline, accept only when dHash is also very close.
    d_dist = hamming(dhash_a, dhash_b)
    return p_dist < (p_threshold + 32) and d_dist < d_threshold


def _cluster_complete_linkage(indices: List[int], frame_numbers: Dict[str, int],
                              p_threshold: int, d_threshold: int,
                              phashes: Dict[str, bytes], dhashes: Dict[str, bytes],
                              max_frame_gap: int) -> List[List[str]]:
    """Complete-linkage clustering over a set of photo filenames.

    Two clusters merge only if *every* cross-pair is a same-moment pair.
    """
    clusters: List[List[str]] = [[i] for i in indices]
    while True:
        merged = False
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                A, B = clusters[i], clusters[j]
                all_same = True
                for a in A:
                    for b in B:
                        if not _same_moment(phashes[a], phashes[b], dhashes[a], dhashes[b],
                                            frame_numbers[a], frame_numbers[b],
                                            p_threshold, d_threshold, max_frame_gap):
                            all_same = False
                            break
                    if not all_same:
                        break
                if all_same:
                    clusters[i] = A + B
                    del clusters[j]
                    merged = True
                    break
            if merged:
                break
        if not merged:
            break
    return clusters


def group_photos(filenames: List[str], frame_numbers: Dict[str, int],
                 phashes: Dict[str, bytes], dhashes: Dict[str, bytes],
                 quality: Dict[str, float],
                 p_threshold: int = 64, d_threshold: int = 32,
                 eligible: set[str] | None = None) -> Dict[str, Any]:
    """Main grouping. Returns structures used by the classifier.

    Returns:
      groups:        list of {"burst": int, "files": [...], "moments": [{"files":[...], "best": str}], ...}
      photo_burst:   {filename: burst_index}
      photo_cluster: {filename: (burst_index, moment_index)}
      photo_duplicate_of: {filename: filename}   (for duplicate photos)
      photo_is_duplicate: {filename: bool}
      cluster_best:  {filename: bool}            (True for keeper photos)
    """
    bursts = group_bursts(filenames, max_gap=C.MAX_FRAME_GAP)
    photo_burst: Dict[str, int] = {}
    for bi, burst in enumerate(bursts):
        for f in burst:
            photo_burst[f] = bi

    groups: List[Dict[str, Any]] = []
    photo_cluster: Dict[str, Any] = {}
    photo_duplicate_of: Dict[str, str] = {}
    photo_is_duplicate: Dict[str, bool] = {}
    cluster_best: Dict[str, bool] = {}

    for bi, burst in enumerate(bursts):
        # Cluster the burst into moments by perceptual hash + frame proximity.
        moments = _cluster_complete_linkage(burst, frame_numbers, p_threshold, d_threshold,
                                           phashes, dhashes, C.SAME_MOMENT_MAX_FRAME_GAP)
        mom_list: List[Dict[str, Any]] = []
        for mi, moment in enumerate(moments):
            # Prefer an eligible photo so an apparent technical score cannot
            # hide an acceptable alternative in the moment.
            moment_sorted = sorted(moment, key=lambda f: (eligible is None or f in eligible,
                                                         quality.get(f, 0.0)), reverse=True)
            best = moment_sorted[0]
            cluster_best[best] = True
            for f in moment:
                photo_cluster[f] = (bi, mi)
                if f != best:
                    photo_duplicate_of[f] = best
                    photo_is_duplicate[f] = True
            mom_list.append({"files": moment_sorted, "best": best})
        groups.append({"burst": bi, "files": burst, "moments": mom_list})

    # Any photo not in a multi-photo moment (singleton) is not a duplicate.
    for f in filenames:
        if f not in photo_is_duplicate:
            photo_is_duplicate[f] = False

    return {
        "groups": groups,
        "photo_burst": photo_burst,
        "photo_cluster": photo_cluster,
        "photo_duplicate_of": photo_duplicate_of,
        "photo_is_duplicate": photo_is_duplicate,
        "cluster_best": cluster_best,
    }
