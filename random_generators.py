"""Selectable deterministic and cryptographic random-number generators.

The five NumPy BitGenerators are exposed through NumPy's Generator API.
Xoshiro256**, XORShift128+ and WELL512a are implemented as Numba-compiled
uint64 streams. ChaCha20 and AES-256-CTR use the ``cryptography`` package.
The OS CSPRNG reads directly from ``os.urandom`` and intentionally ignores
seeds because it is not a deterministic generator.
"""

from __future__ import annotations

import hashlib
import os
import secrets
from typing import Any

import numpy as np
from numba import njit


RANDOM_GENERATOR_OPTIONS = (
    "PCG64",
    "PCG64DXSM",
    "Mersenne Twister (MT19937)",
    "Philox",
    "SFC64",
    "Xoshiro256**",
    "XORShift128+",
    "WELL512a",
    "ChaCha20",
    "AES-256-CTR",
    "OS CSPRNG (SystemRandom)",
)
DEFAULT_RANDOM_GENERATOR = "PCG64"
NONDETERMINISTIC_GENERATORS = frozenset({"OS CSPRNG (SystemRandom)"})


@njit(cache=True)
def _splitmix64_words(seed: np.uint64, count: int) -> np.ndarray:
    result = np.empty(count, dtype=np.uint64)
    state = seed
    for index in range(count):
        state = state + np.uint64(0x9E3779B97F4A7C15)
        value = state
        value = (value ^ (value >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
        value = (value ^ (value >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
        result[index] = value ^ (value >> np.uint64(31))
    return result


@njit(cache=True)
def _xoshiro256ss(count: int, state: np.ndarray) -> np.ndarray:
    output = np.empty(count, dtype=np.uint64)
    for index in range(count):
        result = np.uint64(((state[1] * np.uint64(5)) << np.uint64(7)) | ((state[1] * np.uint64(5)) >> np.uint64(57)))
        result = result * np.uint64(9)
        temporary = state[1] << np.uint64(17)
        state[2] ^= state[0]
        state[3] ^= state[1]
        state[1] ^= state[2]
        state[0] ^= state[3]
        state[2] ^= temporary
        state[3] = (state[3] << np.uint64(45)) | (state[3] >> np.uint64(19))
        output[index] = result
    return output


@njit(cache=True)
def _xorshift128plus(count: int, state: np.ndarray) -> np.ndarray:
    output = np.empty(count, dtype=np.uint64)
    for index in range(count):
        x = state[0]
        y = state[1]
        state[0] = y
        x ^= x << np.uint64(23)
        state[1] = x ^ y ^ (x >> np.uint64(17)) ^ (y >> np.uint64(26))
        output[index] = state[1] + y
    return output


@njit(cache=True)
def _well512a(count: int, state: np.ndarray, index_state: np.ndarray) -> np.ndarray:
    output = np.empty(count, dtype=np.uint64)
    index = int(index_state[0])
    for position in range(count):
        words = np.empty(2, dtype=np.uint32)
        for part in range(2):
            a = state[index]
            c = state[(index + 13) & 15]
            b = a ^ c ^ (a << np.uint32(16)) ^ (c << np.uint32(15))
            c = state[(index + 9) & 15]
            c ^= c >> np.uint32(11)
            a = b ^ c
            state[index] = a
            d = a ^ ((a << np.uint32(5)) & np.uint32(0xDA442D24))
            index = (index + 15) & 15
            a = state[index]
            value = a ^ b ^ d ^ (a << np.uint32(2)) ^ (b << np.uint32(18)) ^ (c << np.uint32(28))
            state[index] = value
            words[part] = value
        output[position] = (np.uint64(words[0]) << np.uint64(32)) | np.uint64(words[1])
    index_state[0] = index
    return output


class RandomSource:
    """Small subset of numpy.random.Generator used by Pixel Generator."""

    def __init__(self, algorithm: str = DEFAULT_RANDOM_GENERATOR, seed: Any = None):
        self.algorithm = str(algorithm)
        if self.algorithm not in RANDOM_GENERATOR_OPTIONS:
            raise ValueError(f"Unsupported random generator: {self.algorithm}")
        self.deterministic = self.algorithm not in NONDETERMINISTIC_GENERATORS
        self.effective_seed = None if not self.deterministic else _normalize_seed(seed)
        self._native = None
        self._custom_state = None
        self._well_index = None
        self._crypto_encryptor = None

        native_classes = {
            "PCG64": np.random.PCG64,
            "PCG64DXSM": np.random.PCG64DXSM,
            "Mersenne Twister (MT19937)": np.random.MT19937,
            "Philox": np.random.Philox,
            "SFC64": np.random.SFC64,
        }
        if self.algorithm in native_classes:
            self._native = np.random.Generator(native_classes[self.algorithm](self.effective_seed))
            return

        if self.algorithm in ("Xoshiro256**", "XORShift128+"):
            words = _splitmix64_words(np.uint64(self.effective_seed & ((1 << 64) - 1)), 4)
            if self.algorithm == "Xoshiro256**":
                if not np.any(words):
                    words[0] = np.uint64(1)
                self._custom_state = words.astype(np.uint64)
            else:
                state = words[:2].astype(np.uint64)
                if not np.any(state):
                    state[0] = np.uint64(1)
                self._custom_state = state
            return

        if self.algorithm == "WELL512a":
            words = _splitmix64_words(np.uint64(self.effective_seed & ((1 << 64) - 1)), 16)
            self._custom_state = (words & np.uint64(0xFFFFFFFF)).astype(np.uint32)
            if not np.any(self._custom_state):
                self._custom_state[0] = np.uint32(1)
            self._well_index = np.zeros(1, dtype=np.int64)
            return

        if self.algorithm in ("ChaCha20", "AES-256-CTR"):
            self._init_crypto_stream()
            return

    def _init_crypto_stream(self):
        try:
            from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        except ImportError as exc:  # pragma: no cover - covered by install requirements
            raise RuntimeError(
                f"{self.algorithm} needs the 'cryptography' package, which is missing "
                "from this Python environment. From the project folder run: "
                "python -m pip install -r requirements.txt. For a Windows EXE, "
                "rebuild with build_windows.bat so the package is bundled."
            ) from exc
        seed_bytes = int(self.effective_seed).to_bytes(16, "little", signed=False)
        key = hashlib.sha256(self.algorithm.encode("ascii") + b":key:" + seed_bytes).digest()
        nonce = hashlib.sha256(self.algorithm.encode("ascii") + b":nonce:" + seed_bytes).digest()[:16]
        if self.algorithm == "ChaCha20":
            cipher = Cipher(algorithms.ChaCha20(key, nonce), mode=None)
        else:
            cipher = Cipher(algorithms.AES(key), modes.CTR(nonce))
        self._crypto_encryptor = cipher.encryptor()

    def _raw(self, count: int) -> np.ndarray:
        count = int(count)
        if count < 0:
            raise ValueError("Random sample size cannot be negative.")
        if self._native is not None:
            return self._native.bit_generator.random_raw(count).astype(np.uint64, copy=False)
        if self.algorithm == "Xoshiro256**":
            return _xoshiro256ss(count, self._custom_state)
        if self.algorithm == "XORShift128+":
            return _xorshift128plus(count, self._custom_state)
        if self.algorithm == "WELL512a":
            return _well512a(count, self._custom_state, self._well_index)
        if self.algorithm == "OS CSPRNG (SystemRandom)":
            return np.frombuffer(os.urandom(count * 8), dtype="<u8").astype(np.uint64, copy=True)
        if self._crypto_encryptor is not None:
            return np.frombuffer(
                self._crypto_encryptor.update(bytes(count * 8)), dtype="<u8"
            ).astype(np.uint64, copy=True)
        raise RuntimeError(f"Generator {self.algorithm} was not initialized.")

    @staticmethod
    def _shape_and_count(size):
        if size is None:
            return None, 1
        if isinstance(size, tuple):
            shape = tuple(int(part) for part in size)
        else:
            shape = (int(size),)
        if any(part < 0 for part in shape):
            raise ValueError("Sample dimensions cannot be negative.")
        return shape, int(np.prod(shape, dtype=np.int64))

    @staticmethod
    def _finish(values, shape, scalar=False):
        if shape is None:
            return values.reshape(-1)[0].item() if scalar else values.reshape(-1)[0]
        return values.reshape(shape)

    def integers(self, low, high=None, size=None, dtype=np.int64, endpoint=False):
        if self._native is not None:
            return self._native.integers(low, high=high, size=size, dtype=dtype, endpoint=endpoint)
        if high is None:
            low, high = 0, int(low)
        low = int(low)
        high = int(high) + (1 if endpoint else 0)
        span = high - low
        if span <= 0 or span > (1 << 64):
            raise ValueError("Invalid integer range for selected generator.")
        shape, count = self._shape_and_count(size)
        raw = self._raw(count)
        if span == (1 << 64):
            values = raw
        else:
            # Rejection sampling avoids modulo bias for bounded integers.
            limit = (1 << 64) - ((1 << 64) % span)
            if limit < (1 << 64):
                accepted = raw[raw < np.uint64(limit)]
                while accepted.size < count:
                    extra = self._raw(max(1, count - accepted.size))
                    accepted = np.concatenate((accepted, extra[extra < np.uint64(limit)]))
                raw = accepted[:count]
            values = (raw % np.uint64(span)).astype(np.uint64, copy=False)
        if low:
            values = values + np.uint64(low)
        try:
            values = values.astype(dtype, copy=False)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"Cannot represent generated integers as {dtype}.") from exc
        return self._finish(values, shape, scalar=(size is None))

    def random(self, size=None):
        if self._native is not None:
            return self._native.random(size=size)
        shape, count = self._shape_and_count(size)
        values = (self._raw(count) >> np.uint64(11)).astype(np.float64) * (1.0 / (1 << 53))
        return self._finish(values, shape, scalar=(size is None))

    def uniform(self, low=0.0, high=1.0, size=None):
        if self._native is not None:
            return self._native.uniform(low=low, high=high, size=size)
        return np.asarray(low) + self.random(size=size) * (np.asarray(high) - np.asarray(low))

    def normal(self, loc=0.0, scale=1.0, size=None):
        if self._native is not None:
            return self._native.normal(loc=loc, scale=scale, size=size)
        shape, count = self._shape_and_count(size)
        pairs = (count + 1) // 2
        u1 = np.maximum(np.asarray(self.random(pairs)), 1.0 / (1 << 53))
        u2 = np.asarray(self.random(pairs))
        radius = np.sqrt(-2.0 * np.log(u1))
        angle = 2.0 * np.pi * u2
        values = np.empty(pairs * 2, dtype=np.float64)
        values[0::2] = radius * np.cos(angle)
        values[1::2] = radius * np.sin(angle)
        values = values[:count] * scale + loc
        if shape is None:
            return float(values[0])
        return values.reshape(shape)

    def choice(self, a, size=None, replace=True, p=None):
        if self._native is not None:
            return self._native.choice(a, size=size, replace=replace, p=p)
        if p is not None:
            raise NotImplementedError("Weighted choice is not used by Pixel Generator.")
        if not replace:
            raise NotImplementedError("Sampling without replacement is not supported.")
        values = np.arange(int(a)) if isinstance(a, (int, np.integer)) else np.asarray(a)
        indices = self.integers(0, len(values), size=size, dtype=np.int64)
        if size is None:
            return values[int(indices)].item() if hasattr(values[int(indices)], "item") else values[int(indices)]
        return values[indices]


def generate_random_seed() -> int:
    """Return a fresh 128-bit seed from the operating system."""
    return secrets.randbits(128)


def _normalize_seed(seed: Any) -> int:
    if seed is None or str(seed).strip() == "":
        return secrets.randbits(128)
    try:
        if isinstance(seed, str):
            text = seed.strip()
            value = int(text, 0) if text.lower().startswith("0x") else int(text, 10)
        else:
            value = int(seed)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Seed must be a whole number (decimal or 0x-prefixed hexadecimal).") from exc
    return value % (1 << 128)


def create_random_generator(algorithm: str = DEFAULT_RANDOM_GENERATOR, seed: Any = None) -> RandomSource:
    """Create one of the supported random sources with a common NumPy-like API."""
    return RandomSource(algorithm=algorithm, seed=seed)
