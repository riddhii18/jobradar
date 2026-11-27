"""Build tiny but real PDF and DOCX files in memory, so tests need no binary fixtures."""

import io
import zipfile


def make_pdf(lines: list[str]) -> bytes:
    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    text_ops = " ".join(f"({esc(line)}) Tj T*" for line in lines)
    stream = f"BT /F1 11 Tf 14 TL 72 720 Td {text_ops} ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % i + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for off in offsets:
        out.write(b"%010d 00000 n \n" % off)
    out.write(
        b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    )
    return out.getvalue()


def make_docx(lines: list[str]) -> bytes:
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    paragraphs = "".join(f"<w:p><w:r><w:t>{line}</w:t></w:r></w:p>" for line in lines)
    body = f"<w:body>{paragraphs}</w:body>"
    document = f'<?xml version="1.0"?><w:document xmlns:w="{ns}">{body}</w:document>'
    content_types = (
        '<?xml version="1.0"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/'
        'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", document)
    return out.getvalue()


RESUME_LINES = [
    "Alex Example - Seattle, WA - alex@example.com",
    "B.S. Computer Science, State University, expected May 2027",
    "Software Engineering Intern, Acme Corp, Jun 2025 - Aug 2025",
    "Built a Python FastAPI service and Postgres data pipeline.",
    "Skills: Python, TypeScript, React, PostgreSQL, Docker",
]

SAMPLE_PROFILE = {
    "contact": {"name": "Alex Example", "email": "alex@example.com", "location": "Seattle, WA"},
    "education": [
        {
            "school": "State University",
            "degree": "B.S.",
            "field": "Computer Science",
            "grad_date": "2027-05",
        }
    ],
    "experiences": [
        {
            "title": "Software Engineering Intern",
            "company": "Acme Corp",
            "start": "2025-06",
            "end": "2025-08",
            "kind": "internship",
            "highlights": ["Built a Python FastAPI service"],
            "skills": ["Python", "FastAPI", "PostgreSQL"],
        }
    ],
    "projects": [],
    "skills": {"languages": ["Python", "TypeScript"], "tools": ["Docker"]},
    "total_years_experience": 0.2,
    "level": "new_grad",
    "target_roles": ["Software Engineer", "Backend Engineer"],
    "related_roles": ["Data Engineer"],
    "search_queries": ["new grad software engineer python"],
    "needs_sponsorship": None,
}
