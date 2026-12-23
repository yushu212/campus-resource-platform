"""Pure-Python ISO/IEC 18004 QR Code SVG generator (Versions 1-6, ECC Level L, Byte mode).

Zero external dependencies so `uv sync --locked` works offline/in CI while producing
genuinely scannable QR codes for classroom check-in screens.
"""

from __future__ import annotations

MAX_QR_UTF8_BYTES = 134

# (total_codewords, data_codewords, ec_codewords_per_block, num_blocks, alignment_centers)
_VERSION_TABLE: dict[int, tuple[int, int, int, int, list[int]]] = {
    1: (26, 19, 7, 1, []),
    2: (44, 34, 10, 1, [6, 18]),
    3: (70, 55, 15, 1, [6, 22]),
    4: (100, 80, 20, 1, [6, 26]),
    5: (134, 108, 26, 1, [6, 30]),
    6: (172, 136, 18, 2, [6, 34]),
}

_GF_EXP = [0] * 512
_GF_LOG = [0] * 256


def _init_galois_field() -> None:
    value = 1
    for index in range(255):
        _GF_EXP[index] = value
        _GF_LOG[value] = index
        value <<= 1
        if value & 0x100:
            value ^= 0x11D
    for index in range(255, 512):
        _GF_EXP[index] = _GF_EXP[index - 255]


_init_galois_field()


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator_poly(degree: int) -> list[int]:
    poly = [1]
    for index in range(degree):
        next_poly = [0] * (len(poly) + 1)
        factor = _GF_EXP[index]
        for pos, coeff in enumerate(poly):
            next_poly[pos] ^= coeff
            next_poly[pos + 1] ^= _gf_mul(coeff, factor)
        poly = next_poly
    return poly


def _rs_remainder(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator_poly(ec_len)
    rem = [0] * ec_len
    for byte in data:
        lead = byte ^ rem[0]
        rem = rem[1:] + [0]
        if lead != 0:
            for idx in range(ec_len):
                rem[idx] ^= _gf_mul(gen[idx + 1], lead)
    return rem


def _pick_version(byte_len: int) -> int:
    for version, (_total, data_cw, _ec, _blocks, _centers) in _VERSION_TABLE.items():
        if byte_len + 2 <= data_cw:
            return version
    raise ValueError(f"QR payload too long ({byte_len} bytes; max 134 bytes for V6-L)")


def _encode_data_codewords(payload: bytes, total_data_cw: int) -> list[int]:
    bits: list[int] = [0, 1, 0, 0]  # Byte mode indicator (0100)
    length = len(payload)
    bits.extend((length >> shift) & 1 for shift in range(7, -1, -1))
    for byte in payload:
        bits.extend((byte >> shift) & 1 for shift in range(7, -1, -1))
    capacity_bits = total_data_cw * 8
    terminator = min(4, capacity_bits - len(bits))
    bits.extend([0] * terminator)
    while len(bits) % 8 != 0:
        bits.append(0)
    codewords = [
        sum(bits[offset + bit] << (7 - bit) for bit in range(8))
        for offset in range(0, len(bits), 8)
    ]
    pad_bytes = (0xEC, 0x11)
    pad_idx = 0
    while len(codewords) < total_data_cw:
        codewords.append(pad_bytes[pad_idx % 2])
        pad_idx += 1
    return codewords


def _build_bitstream(payload: bytes, version: int) -> list[int]:
    _total_cw, data_cw, ec_cw, num_blocks, _centers = _VERSION_TABLE[version]
    raw_data = _encode_data_codewords(payload, data_cw)
    block_size = data_cw // num_blocks
    data_blocks = [raw_data[i * block_size : (i + 1) * block_size] for i in range(num_blocks)]
    ec_blocks = [_rs_remainder(block, ec_cw) for block in data_blocks]
    interleaved: list[int] = []
    for col in range(block_size):
        for blk in data_blocks:
            interleaved.append(blk[col])
    for col in range(ec_cw):
        for blk in ec_blocks:
            interleaved.append(blk[col])
    stream: list[int] = []
    for byte in interleaved:
        stream.extend((byte >> shift) & 1 for shift in range(7, -1, -1))
    if version >= 2:
        stream.extend([0] * 7)
    return stream


def _place_finder(
    matrix: list[list[int | None]], reserved: list[list[bool]], top: int, left: int
) -> None:
    size = len(matrix)
    for dr in range(-1, 8):
        for dc in range(-1, 8):
            r, c = top + dr, left + dc
            if 0 <= r < size and 0 <= c < size:
                if 0 <= dr <= 6 and 0 <= dc <= 6:
                    dark = dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4)
                    matrix[r][c] = 1 if dark else 0
                else:
                    matrix[r][c] = 0
                reserved[r][c] = True


def _place_alignment(
    matrix: list[list[int | None]], reserved: list[list[bool]], center_r: int, center_c: int
) -> None:
    for dr in range(-2, 3):
        for dc in range(-2, 3):
            r, c = center_r + dr, center_c + dc
            dark = max(abs(dr), abs(dc)) in (0, 2)
            matrix[r][c] = 1 if dark else 0
            reserved[r][c] = True


def _format_bits(mask_id: int) -> int:
    # ECC Level L indicator is 0b01
    data = (0b01 << 3) | (mask_id & 0b111)
    rem = data << 10
    for shift in range(14, 9, -1):
        if (rem >> shift) & 1:
            rem ^= 0x537 << (shift - 10)
    return ((data << 10) | rem) ^ 0x5412


def _write_format_info(matrix: list[list[int]], mask_id: int) -> None:
    size = len(matrix)
    fmt = _format_bits(mask_id)
    top_left_coords = [
        (0, 8),
        (1, 8),
        (2, 8),
        (3, 8),
        (4, 8),
        (5, 8),
        (7, 8),
        (8, 8),
        (8, 7),
        (8, 5),
        (8, 4),
        (8, 3),
        (8, 2),
        (8, 1),
        (8, 0),
    ]
    split_coords = [
        (8, size - 1),
        (8, size - 2),
        (8, size - 3),
        (8, size - 4),
        (8, size - 5),
        (8, size - 6),
        (8, size - 7),
        (8, size - 8),
        (size - 7, 8),
        (size - 6, 8),
        (size - 5, 8),
        (size - 4, 8),
        (size - 3, 8),
        (size - 2, 8),
        (size - 1, 8),
    ]
    for bit_index in range(15):
        bit = (fmt >> bit_index) & 1
        r1, c1 = top_left_coords[bit_index]
        r2, c2 = split_coords[bit_index]
        matrix[r1][c1] = bit
        matrix[r2][c2] = bit


def _mask_bit(mask_id: int, r: int, c: int) -> bool:
    if mask_id == 0:
        return (r + c) % 2 == 0
    if mask_id == 1:
        return r % 2 == 0
    if mask_id == 2:
        return c % 3 == 0
    if mask_id == 3:
        return (r + c) % 3 == 0
    if mask_id == 4:
        return (r // 2 + c // 3) % 2 == 0
    if mask_id == 5:
        return (r * c) % 2 + (r * c) % 3 == 0
    if mask_id == 6:
        return ((r * c) % 2 + (r * c) % 3) % 2 == 0
    return ((r + c) % 2 + (r * c) % 3) % 2 == 0


def _penalty_score(grid: list[list[int]]) -> int:
    size = len(grid)
    score = 0
    for line in grid:
        run_val, run_len = line[0], 1
        for cell in line[1:]:
            if cell == run_val:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_val, run_len = cell, 1
        if run_len >= 5:
            score += 3 + (run_len - 5)
    for col in range(size):
        run_val, run_len = grid[0][col], 1
        for row in range(1, size):
            cell = grid[row][col]
            if cell == run_val:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_val, run_len = cell, 1
        if run_len >= 5:
            score += 3 + (run_len - 5)
    for r in range(size - 1):
        for c in range(size - 1):
            val = grid[r][c]
            if val == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]:
                score += 3
    return score


def build_qr_matrix(text: str) -> list[list[int]]:
    """Encode UTF-8 text into a 2D QR module matrix (1 = dark, 0 = light)."""
    payload = text.encode("utf-8")
    version = _pick_version(len(payload))
    size = 17 + 4 * version
    matrix: list[list[int | None]] = [[None] * size for _ in range(size)]
    reserved: list[list[bool]] = [[False] * size for _ in range(size)]

    _place_finder(matrix, reserved, 0, 0)
    _place_finder(matrix, reserved, 0, size - 7)
    _place_finder(matrix, reserved, size - 7, 0)

    centers = _VERSION_TABLE[version][4]
    for r in centers:
        for c in centers:
            if (r < 9 and c < 9) or (r < 9 and c > size - 10) or (r > size - 10 and c < 9):
                continue
            _place_alignment(matrix, reserved, r, c)

    for idx in range(8, size - 8):
        bit = 1 if idx % 2 == 0 else 0
        if not reserved[6][idx]:
            matrix[6][idx] = bit
            reserved[6][idx] = True
        if not reserved[idx][6]:
            matrix[idx][6] = bit
            reserved[idx][6] = True

    # Dark module and reserved format-info slots
    matrix[size - 8][8] = 1
    reserved[size - 8][8] = True
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
            if matrix[8][i] is None:
                matrix[8][i] = 0
            if matrix[i][8] is None:
                matrix[i][8] = 0
    for i in range(8):
        reserved[8][size - 1 - i] = True
        if matrix[8][size - 1 - i] is None:
            matrix[8][size - 1 - i] = 0
    for i in range(7):
        reserved[size - 1 - i][8] = True
        if matrix[size - 1 - i][8] is None:
            matrix[size - 1 - i][8] = 0

    bits = _build_bitstream(payload, version)
    bit_pos = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for row in rows:
            for dc in (0, -1):
                c = col + dc
                if not reserved[row][c]:
                    matrix[row][c] = bits[bit_pos] if bit_pos < len(bits) else 0
                    bit_pos += 1
        upward = not upward
        col -= 2

    base = [[int(cell or 0) for cell in row] for row in matrix]
    best_grid: list[list[int]] | None = None
    best_score: int | None = None
    for mask_id in range(8):
        candidate = [row[:] for row in base]
        for r in range(size):
            for c in range(size):
                if not reserved[r][c] and _mask_bit(mask_id, r, c):
                    candidate[r][c] ^= 1
        _write_format_info(candidate, mask_id)
        score = _penalty_score(candidate)
        if best_score is None or score < best_score:
            best_score = score
            best_grid = candidate
    assert best_grid is not None
    return best_grid


def render_qr_svg(text: str, quiet_zone: int = 4) -> str:
    """Render a compact, crisp SVG QR code with a standard 4-module quiet zone."""
    grid = build_qr_matrix(text)
    size = len(grid)
    total = size + quiet_zone * 2
    commands: list[str] = []
    for r, row in enumerate(grid):
        for c, cell in enumerate(row):
            if cell:
                x, y = c + quiet_zone, r + quiet_zone
                commands.append(f"M{x},{y}h1v1h-1z")
    path_data = "".join(commands)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'shape-rendering="crispEdges" role="img" aria-label="房间动态签到二维码">'
        f'<rect width="{total}" height="{total}" fill="#ffffff"/>'
        f'<path d="{path_data}" fill="#24372f"/>'
        f"</svg>"
    )
