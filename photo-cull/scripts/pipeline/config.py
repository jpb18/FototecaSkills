"""Configuration for the local photographic pre-culling pipeline.

All thresholds are tuned on the actual batch. The pipeline is deliberately
CONSERVATIVE: in doubt we KEEP, never REJECT. A photo is only rejected when
there is clear evidence of a defect.
"""
from __future__ import annotations

import os

# --- Paths -----------------------------------------------------------------
# The pipeline is portable: SOURCE_DIR and the output paths are set by
# run_pipeline.py from the CLI arguments. The face model is bundled next to
# this package (../models/face_landmarker.task relative to pipeline/).
SOURCE_DIR = None
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT_DIR = None
THUMB_DIR = None
REPORT_PATH = None
METADATA_PATH = None
SCORES_PATH = None
MODEL_DIR = os.path.join(HERE, "models")
FACE_MODEL = os.path.join(MODEL_DIR, "face_landmarker.task")
OCEC_MODEL = os.path.join(MODEL_DIR, "ocec_s.onnx")
# Saliency model bundled with photo-develop, used to find the subject.
FOCALNET_MODEL = os.path.join(os.path.dirname(os.path.dirname(HERE)), "photo-develop",
                              "scripts", "models", "focalnet.onnx")

# Extensions to treat as a photo (JPG preview + ARW raw pair). We analyze the
# JPG (the file the user will keep) and read EXIF from both.
JPEG_EXT = ".jpg"
RAW_EXT = ".arw"

# --- Analysis resolution ----------------------------------------------------
# Pixel metrics (sharpness / motion / exposure / banding) are computed on a
# downscaled copy. Fast, and still plenty of resolution for all of them.
ANALYSIS_WIDTH = 1600
THUMB_WIDTH = 420       # thumbnail width for the HTML report

# --- Grouping ---------------------------------------------------------------
# Shots whose frame numbers are contiguous (no gaps) are treated as one
# "burst sequence". A gap of more than MAX_FRAME_GAP frames splits the sequence.
MAX_FRAME_GAP = 2
# Perceptual-hash thresholds for near-duplicate (same-moment) clustering.
# Both hashes are 256-bit, so a threshold is a count of differing bits.
# A photo is a "duplicate" of another when their pHash Hamming distance is below
# PHASH_DUP_THRESHOLD (primary) — or borderline pHash (within +32) with a close
# dHash (supporting signal). Conservative: only near-identical shots are flagged
# as duplicates.
PHASH_DUP_THRESHOLD = 64    # ~25% of 256 bits: primary "same moment" signal
DHASH_DUP_THRESHOLD = 32    # ~12.5% of 256 bits: strict supporting signal for borderline pHash
# Two photos are only the same moment when they are also close in the shot
# sequence. The stage/background is constant across an event, so different
# moments (different people) can have close perceptual hashes; the frame gap
# prevents merging photos that are far apart in time. Tuned so genuine
# sequences (<= ~21 frames) stay together while "same scene later" frames
# (>= ~40 frames away) are split off.
SAME_MOMENT_MAX_FRAME_GAP = 30

# --- Sharpness (Laplacian variance on the downscaled grayscale image) -------
# Absolute values in the ANALYSIS_WIDTH space; tuned on the batch.
SHARP_REJECT = 6.0      # below this = very likely out of focus / motion blur
SHARP_KEEP = 8.5        # above this = comfortably sharp

# --- Subject focus (fine/coarse detail inside the salient region) ----------
# A frame whose subject is below SUBJECT_SOFT_RATIO x the session median is
# "soft": it loses the group lead to a sharp frame of the same moment, or
# leaves the delivery when the whole moment is soft. Tuned on a stage session
# where missed focus measured 0.23-0.30 against a median of 0.44.
SUBJECT_SOFT_RATIO = 0.78
SUBJECT_SOFT_FALLBACK = 0.30     # absolute limit for very small batches
SUBJECT_SOFT_PENALTY = 15.0      # score points taken off when choosing leaders

# --- Motion-blur directional detection --------------------------------------
# motion_ratio = min(std(gx), std(gy)) / max(std(gx), std(gy)) in [0,1].
# Low = strong directional motion blur; high = no directional motion blur.
MOTION_REJECT = 0.30    # below this = strong directional motion blur (REJECT w/ low sharpness)
MOTION_OK = 0.60        # above this = no meaningful directional motion blur

# --- Exposure ---------------------------------------------------------------
# Fraction of pixels clipped in highlights / shadows (0..1).
HIGHLIGHT_CLIP_REJECT = 0.12   # >12% clipped highlights -> overexposed
SHADOW_CLIP_REJECT = 0.15      # >15% clipped shadows -> underexposed
HIGHLIGHT_CLIP_OK = 0.03       # <=3% -> fine
SHADOW_CLIP_OK = 0.05          # <=5% -> fine (deep shadows are normal indoors)
# Mean-luminance comfort band (0..255). Outside => REVIEW.
MEAN_LUM_HIGH = 215
MEAN_LUM_LOW = 45

# --- LED horizontal banding -------------------------------------------------
# Score = concentration of the strongest fine-period spectral peak (0..~0.5).
# Higher = stronger periodic horizontal banding.
BANDING_REJECT = 0.30   # only the most extreme concentration -> reject
BANDING_OK = 0.25       # above this -> review
# Frequency band (in periods, px) considered "banding" (fine stripes).
BAND_PERIOD_MIN = 2.0
BAND_PERIOD_MAX = 100.0

# --- Face / eye (mediapipe FaceLandmarker + OCEC) ----------------------------
# Eye Aspect Ratio (EAR) = (|p2-p6| + |p3-p5|) / (2*|p1-p4|).
# Open eye ~ 0.28-0.40; closed eye < 0.18.
EAR_CLOSED = 0.18       # below this -> eye appears closed
EAR_CLOSED_VERY = 0.15  # very low EAR (can trust EAR alone when OCEC unavailable)
EAR_WARN = 0.26         # below this -> possibly mid-blink (INDETERMINATE)
# Frontality: eye-span / ear-span. Frontal faces ~ 0.5-0.65; profile views much
# higher. Above this we treat the face as profile -> INDETERMINATE.
PROFILE_RATIO_MAX = 1.2
# OCEC classifier (learned open/closed eye). prob_open < OCEC_CLOSED = closed.
OCEC_CLOSED = 0.50
# Minimum eye-crop size (px) for the OCEC classifier to be reliable.
EYE_MIN_W = 15
EYE_MIN_H = 8
# Minimum face pixel area (fraction of image) to trust the face result.
MIN_FACE_AREA = 0.0015
# Face detection settings.
FACE_MIN_DET_CONF = 0.30
FACE_MIN_PRESENCE_CONF = 0.30
FACE_NUM_FACES = 6
# Width (px) that face-detection tiles are resized to. Keeping the face large
# relative to the detector's internal resolution improves recall on small faces.
FACE_TARGET_WIDTH = 1200

# --- Composite score weights (must sum to 1.0) ------------------------------
WEIGHTS = {
    "sharpness": 0.30,
    "motion": 0.15,
    "exposure": 0.20,
    "banding": 0.15,
    "face": 0.20,
}
