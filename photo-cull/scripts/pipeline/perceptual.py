"""Perceptual hashes for near-duplicate photo detection.

Two photos are "the same shot" when their perceptual hashes are close. We use
two complementary hashes:

  * **pHash** (perceptual hash, 16x16 DCT, 256 bits) — robust to compression and
    small lighting/contrast changes. Good for "same scene, minor variation".
  * **dHash** (difference hash, 16x16 gradient, 256 bits) — robust to brightness
    shifts. Good for "same scene" with exposure differences.

Both are returned as 32-byte (256-bit) little-endian values. Similarity is the
Hamming distance between the two byte representations (number of differing bits);
lower = more similar.
"""
from __future__ import annotations

import numpy as np
import cv2
from typing import Tuple


def _resize_gray(path_or_img, size: int = 32) -> np.ndarray:
    if isinstance(path_or_img, str):
        img = cv2.imread(path_or_img, cv2.IMREAD_GRAYSCALE)
        if img is None:
            raise FileNotFoundError(path_or_img)
    else:
        img = path_or_img
        if img.ndim == 3:
            img = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return cv2.resize(img, (size, size), interpolation=cv2.INTER_AREA)


def phash(path: str, size: int = 32) -> bytes:
    """Compute the 256-bit perceptual (DCT) hash of an image.

    Returns a 32-byte little-endian value.
    """
    gray = _resize_gray(path, size)
    # Low-pass filter (Gaussian) to remove high-frequency noise.
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    # 2D DCT (Type-II). We use the standard 16x16 block.
    f = np.fft.rfft2(gray)
    # Use only the 16x16 low-frequency components (upper-left block) after
    # applying the DCT. We approximate the DCT with the real FFT and take the
    # low-frequency block (the DCT is real-valued; rfft gives the real part).
    # For the perceptual hash we take the 16x16 low-frequency block of the DCT.
    dct = _dct2(gray)
    # Take the 16x16 block (size x size).
    block = dct[:size // 2, :size // 2]  # 16x16
    # Compare each value to the median.
    med = np.median(block)
    bits = block < med
    # Pack into 32 bytes (256 bits).
    bits = bits.astype(np.uint8)
    # Pack row-major into bytes.
    packed = np.packbits(bits, axis=1)  # (16, 32)
    return packed.tobytes()


def _dct2(x: np.ndarray) -> np.ndarray:
    """2D DCT (Type-II) on a square-ish image using a DCT matrix (fast)."""
    # Build the 1D DCT basis (Type-II) and apply.
    n = x.shape[0]
    m = x.shape[1]
    # 1D DCT-II matrix: C[n][k] = cos(pi * k * (2*i + 1) / (2*n))
    idx = np.arange(n)
    # We build the transform matrix for rows (n) then columns (m).
    # Row transform: X[k] = sum_i x[i] * cos(pi*k*(2*i+1)/(2*n))
    # This is n x n. For n=32 this is fine.
    i = idx[:, None]  # (n,1)
    k = idx[None, :]  # (1,n)
    C = np.cos(np.pi * k * (2 * i + 1) / (2 * n))
    # Normalize (not strictly needed for phash since we only compare to median).
    x_float = x.astype(np.float64)
    X = C @ x_float  # (n, n)
    # Column transform: for each column j, compute DCT over rows.
    j = np.arange(m)
    idx_m = np.arange(m)
    i2 = idx_m[:, None]
    k2 = idx_m[None, :]
    C2 = np.cos(np.pi * k2 * (2 * i2 + 1) / (2 * m))
    X = X @ C2.T  # (n, m)
    return X


def dhash(path: str, size: int = 16) -> bytes:
    """Compute the 256-bit difference (gradient) hash of an image.

    Returns a 32-byte (256-bit) value. The image is resized to (size+1) columns
    x size rows so that the horizontal gradient is a size x size (256-bit)
    matrix; the bit is set where the right pixel is brighter than the left.
    """
    img = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise FileNotFoundError(path)
    # Resize so the horizontal gradient is size x size. dsize is (width, height).
    gray = cv2.resize(img, (size + 1, size), interpolation=cv2.INTER_AREA)
    gray = gray.astype(np.float64)
    # Horizontal gradient: right pixel minus left pixel -> (size, size)
    grad = gray[:, 1:] - gray[:, :-1]
    # Bit is set where the right pixel is brighter than the left.
    bits = (grad > 0).astype(np.uint8)
    packed = np.packbits(bits, axis=1)  # (size, size // 8)
    return packed.tobytes()  # 32 bytes (256 bits)


def hamming(a: bytes, b: bytes) -> int:
    """Hamming distance (number of differing bits) between two 32-byte hashes."""
    ai = int.from_bytes(a, "little")
    bi = int.from_bytes(b, "little")
    return (ai ^ bi).bit_count()


def hashes(path: str) -> Tuple[bytes, bytes]:
    """Return (phash, dhash) for an image path."""
    return phash(path), dhash(path)
