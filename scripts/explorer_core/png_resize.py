from __future__ import annotations

import binascii
import struct
import zlib
from typing import List, Optional, Tuple


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

_SUPPORTED_CHANNELS = {
    0: 1,
    2: 3,
    4: 2,
    6: 4,
}


class PngResizeError(ValueError):
    """Raised when PNG bytes cannot be decoded by the lightweight resizer."""


def shrink_png(data: bytes, *, max_dimension: Optional[int] = 500) -> bytes:
    if not max_dimension or max_dimension <= 0:
        return data
    try:
        image = _decode_png(data)
    except PngResizeError:
        return data

    width, height, color_type, pixels = image
    largest = max(width, height)
    if largest <= max_dimension:
        return data

    scale = max_dimension / largest
    target_width = max(1, int(round(width * scale)))
    target_height = max(1, int(round(height * scale)))
    channels = _SUPPORTED_CHANNELS[color_type]
    resized = _resize_nearest(pixels, width, height, target_width, target_height, channels)
    return _encode_png(target_width, target_height, color_type, resized)


def png_dimensions(data: bytes) -> Optional[Tuple[int, int]]:
    try:
        width, height, _color_type, _pixels = _decode_png(data, decode_pixels=False)
    except PngResizeError:
        return None
    return width, height


def _decode_png(data: bytes, *, decode_pixels: bool = True):
    if not data.startswith(PNG_SIGNATURE):
        raise PngResizeError("Not a PNG file.")

    pos = len(PNG_SIGNATURE)
    width = height = bit_depth = color_type = interlace = None
    idat_chunks: List[bytes] = []

    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        chunk_type = data[pos + 4 : pos + 8]
        chunk_data_start = pos + 8
        chunk_data_end = chunk_data_start + length
        crc_end = chunk_data_end + 4
        if crc_end > len(data):
            raise PngResizeError("PNG chunk exceeds file length.")
        chunk_data = data[chunk_data_start:chunk_data_end]
        pos = crc_end

        if chunk_type == b"IHDR":
            if length != 13:
                raise PngResizeError("Invalid IHDR length.")
            width, height, bit_depth, color_type, _compression, _filter, interlace = struct.unpack(
                ">IIBBBBB", chunk_data
            )
        elif chunk_type == b"IDAT":
            idat_chunks.append(chunk_data)
        elif chunk_type == b"IEND":
            break

    if width is None or height is None or bit_depth is None or color_type is None or interlace is None:
        raise PngResizeError("PNG missing IHDR.")
    if bit_depth != 8 or color_type not in _SUPPORTED_CHANNELS or interlace != 0:
        raise PngResizeError("Unsupported PNG format.")
    if not decode_pixels:
        return width, height, color_type, b""

    channels = _SUPPORTED_CHANNELS[color_type]
    row_bytes = width * channels
    try:
        raw = zlib.decompress(b"".join(idat_chunks))
    except zlib.error as exc:
        raise PngResizeError("Invalid IDAT data.") from exc

    expected = (row_bytes + 1) * height
    if len(raw) < expected:
        raise PngResizeError("PNG scanline data is truncated.")

    rows = bytearray()
    previous = bytes(row_bytes)
    offset = 0
    for _row in range(height):
        filter_type = raw[offset]
        offset += 1
        scanline = bytearray(raw[offset : offset + row_bytes])
        offset += row_bytes
        _unfilter_scanline(scanline, previous, filter_type, channels)
        rows.extend(scanline)
        previous = bytes(scanline)

    return width, height, color_type, bytes(rows)


def _unfilter_scanline(scanline: bytearray, previous: bytes, filter_type: int, bytes_per_pixel: int) -> None:
    if filter_type == 0:
        return
    for index in range(len(scanline)):
        left = scanline[index - bytes_per_pixel] if index >= bytes_per_pixel else 0
        up = previous[index]
        up_left = previous[index - bytes_per_pixel] if index >= bytes_per_pixel else 0
        if filter_type == 1:
            value = scanline[index] + left
        elif filter_type == 2:
            value = scanline[index] + up
        elif filter_type == 3:
            value = scanline[index] + ((left + up) // 2)
        elif filter_type == 4:
            value = scanline[index] + _paeth(left, up, up_left)
        else:
            raise PngResizeError(f"Unsupported PNG filter type: {filter_type}")
        scanline[index] = value & 0xFF


def _resize_nearest(data: bytes, width: int, height: int, target_width: int, target_height: int, channels: int) -> bytes:
    resized = bytearray(target_width * target_height * channels)
    for target_y in range(target_height):
        source_y = min(height - 1, int(target_y * height / target_height))
        for target_x in range(target_width):
            source_x = min(width - 1, int(target_x * width / target_width))
            source_offset = (source_y * width + source_x) * channels
            target_offset = (target_y * target_width + target_x) * channels
            resized[target_offset : target_offset + channels] = data[source_offset : source_offset + channels]
    return bytes(resized)


def _encode_png(width: int, height: int, color_type: int, pixels: bytes) -> bytes:
    channels = _SUPPORTED_CHANNELS[color_type]
    row_bytes = width * channels
    scanlines = bytearray()
    for y in range(height):
        scanlines.append(0)
        start = y * row_bytes
        scanlines.extend(pixels[start : start + row_bytes])

    return b"".join(
        [
            PNG_SIGNATURE,
            _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)),
            _chunk(b"IDAT", zlib.compress(bytes(scanlines), level=6)),
            _chunk(b"IEND", b""),
        ]
    )


def _chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = binascii.crc32(chunk_type)
    crc = binascii.crc32(data, crc) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _paeth(left: int, up: int, up_left: int) -> int:
    estimate = left + up - up_left
    distance_left = abs(estimate - left)
    distance_up = abs(estimate - up)
    distance_up_left = abs(estimate - up_left)
    if distance_left <= distance_up and distance_left <= distance_up_left:
        return left
    if distance_up <= distance_up_left:
        return up
    return up_left
