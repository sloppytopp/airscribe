"""AirScribe: open or record RTL-SDR IQ data, decode it, print one report."""
import os

# SPDX-License-Identifier: GPL-3.0-only
__version__ = "1.0.0"
# keep the number-crunching library from taking every processor core
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
