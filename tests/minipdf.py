"""A PDF small enough to write by hand, for the tests that read one.

No PDF writer is among the project's dependencies, and a fixture file would
hide what is on its pages. `pdf(["page one", "page two"])` is a valid file
with those lines on those pages, in Helvetica; `pdf([""])` is a page with
nothing to extract, which is what a scan looks like to a text reader.
`placed(...)` puts each word and rule where a test says.
"""

from __future__ import annotations


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def placed(pages: list[list[tuple]]) -> bytes:
    """A PDF laid out by hand: each page a list of ("text", x, y, words) and
    ("line", x0, y0, x1, y1) drawn in points from the bottom-left, the way a
    bank's statement positions its columns and rules its boxes."""
    streams = []
    for items in pages:
        ops = []
        for item in items:
            if item[0] == "text":
                _, x, y, words = item
                ops.append(f"BT /F1 9 Tf {x} {y} Td ({_escape(words)}) Tj ET")
            else:
                _, x0, y0, x1, y1 = item
                ops.append(f"{x0} {y0} m {x1} {y1} l S")
        streams.append("\n".join(ops).encode("cp1252"))
    return _document(streams)


def pdf(pages: list[str]) -> bytes:
    streams = []
    for text in pages:
        lines = [_escape(line) for line in text.split("\n")]
        body = "BT /F1 10 Tf 12 TL 40 800 Td " + " ".join(
            f"({line}) Tj T*" for line in lines) + " ET"
        streams.append(body.encode("cp1252"))  # WinAnsi: the euro sign fits
    return _document(streams)


def _document(pages: list[bytes]) -> bytes:
    objs: list[bytes] = []
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(len(pages)))
    font = 3 + 2 * len(pages)
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    for i, stream in enumerate(pages):
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Contents {4 + 2 * i} 0 R "
            f"/Resources << /Font << /F1 {font} 0 R >> >> >>".encode())
        objs.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica"
                b" /Encoding /WinAnsiEncoding >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for n, obj in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, obj)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objs) + 1, xref)
    return bytes(out)
