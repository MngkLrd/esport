"""GEOM14 footer repair for V7 regenerated topology. Offsets verified against all six donor GEOM resources."""
import struct as S

def clean_footer(raw, start):
    p = start
    end = 56 + S.unpack_from('<I', raw, 52)[0]
    def count():
        nonlocal p
        assert p + 4 <= end
        n = S.unpack_from('<I', raw, p)[0]
        p += 4
        return n
    def skip(n):
        nonlocal p
        assert 0 <= n <= end-p
        p += n
    for _ in range(count()):
        skip(4)
        n = count()
        skip(8*n)
    n = count()
    skip(6*n)
    n = count()
    skip(66*n)
    bones = p
    n = count()
    skip(4*n)
    assert p == end
    assert end + 4 + 16*S.unpack_from('<I', raw, end)[0] == len(raw)
    # The regenerated topology invalidates old index-based tables.
    # Preserve the source bone palette and TGI table, but write three valid zero counts.
    return bytes(12) + raw[bones:]
