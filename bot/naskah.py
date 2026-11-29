"""Mesin naskah dinas: dari data surat (JSON) ke PDF dan Word (.docx).

Format mengikuti ketentuan umum Permendagri 1/2023: A4, Arial 12, margin
kiri 3 cm, kanan 2 cm, bawah 2,5 cm, nomor halaman di tengah atas mulai
halaman 2, tembusan tanpa "arsip", kepala daerah tanpa NIP.
Tanpa pip install: PDF dibuat Chrome headless, DOCX dirakit sebagai XML.
"""
import html
import io
import os
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path

import render  # memakai pencari Chrome yang sama

JUDUL = {"surat_tugas": "SURAT TUGAS", "surat_edaran": "SURAT EDARAN", "surat_keterangan": "SURAT KETERANGAN",
         "spmt": "SURAT PERNYATAAN MELAKSANAKAN TUGAS", "nota_dinas": "NOTA DINAS"}
NAMA_JENIS = {"surat_dinas": "Surat Dinas", "undangan": "Surat Undangan", "nota_dinas": "Nota Dinas", "surat_tugas": "Surat Tugas",
              "surat_edaran": "Surat Edaran", "surat_keterangan": "Surat Keterangan", "surat_pengantar": "Surat Pengantar",
              "spmt": "Surat Pernyataan Melaksanakan Tugas"}


def layout(L):
    j = L.get("jenis", "surat_dinas")
    return "nota" if j == "nota_dinas" else "judul" if j in JUDUL else "surat"


def ttd_of(L, kop):
    t = dict(L.get("ttd") or {})
    for k in ("jabatan", "nama", "pangkat", "nip", "mode", "an", "mid"):
        t[k] = t.get(k) or kop.get(k, "")
    if kop.get("jenis") in ("jab", "kepala_daerah") and (t.get("mode") or "def") == "def":
        t["nip"] = ""  # kepala daerah tidak mencantumkan NIP
    m, jab = (t.get("mode") or "def").lower(), t.get("jabatan") or ""
    if m == "an":
        lines = [f"a.n. {t.get('an') or '....'}", jab]
    elif m == "anub":
        lines = [f"a.n. {t.get('an') or '....'}", t.get("mid") or "....", "u.b.", jab]
    elif m in ("plt", "plh"):
        lines = [f"{'Plt.' if m == 'plt' else 'Plh.'} {jab}"]
    else:
        lines = [jab]
    t["lines"] = [x for x in lines if x]
    t["underline"] = str(kop.get("garis_bawah", "ya")).lower() not in ("tidak", "no", "0", "false")
    return t


def clean_tembusan(L):
    out = []
    for t in (L.get("tembusan") or []):
        t = re.sub(r"\(?\s*sebagai laporan\s*\)?", "", str(t or ""), flags=re.I).strip(" ,;.")
        if t and "arsip" not in t.lower():
            out.append(t)
    return out


def kop_lines(kop):
    lines = [kop.get(k) for k in ("b1", "b2", "b3") if kop.get(k)]
    if not lines:  # kompatibel dengan isian lama
        lines = [x for x in (kop.get("pemda"), kop.get("instansi")) if x]
    kontak = ", ".join(f"{lbl} {kop[k]}" for k, lbl in (("telp", "Telepon"), ("faks", "Faksimile"), ("laman", "Laman"), ("email", "Pos-el")) if kop.get(k))
    alamat = kop.get("alamat") or ""
    if kop.get("kodepos"):
        alamat = f"{alamat} Kode Pos {kop['kodepos']}".strip()
    return lines, alamat, kontak or kop.get("kontak", "")


def nomor_dari(kop, kode, tahun):
    pola = kop.get("pola") or ""
    vals = {"kode": kode or "....", "urut": "......", "unit": kop.get("unit") or "....", "tahun": str(tahun)}
    if "{" in pola:
        try:
            return pola.format(**vals)
        except Exception:
            pass
    return "/".join([vals["kode"], vals["urut"], vals["unit"], vals["tahun"]])


# ---------------------------------------------------------------- HTML / PDF
def to_html(L, kop, logo_b64=None, draft_note=True):
    e = lambda s: html.escape(str(s or ""))
    lay, t = layout(L), ttd_of(L, kop)
    klines, alamat, kontak = kop_lines(kop)
    jab_kop = kop.get("jenis") in ("jab", "kepala_daerah")
    logo = f'<img src="data:image/png;base64,{logo_b64}" alt="">' if logo_b64 else ""
    draf = ('@bottom-center{content:"DRAF — periksa nomor, kode klasifikasi, dan isi sebelum ditandatangani";font:8pt Arial,sans-serif;color:#888}'
            if draft_note else "")
    out = [f'''<!DOCTYPE html><html><head><meta charset="utf-8"><style>
@page{{size:A4;margin:2cm 2cm 2.5cm 3cm;@top-center{{content:counter(page);font:12pt Arial,"Liberation Sans",sans-serif}}{draf}}}
@page:first{{@top-center{{content:none}}}}
body{{font:12pt/1.5 Arial,"Liberation Sans",Helvetica,sans-serif;color:#000;margin:0}}
.kop{{display:flex;align-items:center;border-bottom:4px double #000;padding-bottom:6px;margin-bottom:14px}}
.kop img{{width:2.2cm;height:auto}} .kop .t{{flex:1;text-align:center}} .kop img+.t{{padding-right:2.2cm}}
.kop .l1{{font-size:14pt;font-weight:bold;line-height:1.2}} .kop .l2{{font-size:15pt;font-weight:bold;line-height:1.25}} .kop .a{{font-size:10pt;line-height:1.3}}
table.m td{{vertical-align:top;padding:0 6px 0 0}} table.r{{margin:4px 0 8px 1.25cm}} table.r td{{vertical-align:top;padding:0 6px 0 0}}
p{{margin:0 0 6px;text-align:justify;text-indent:1.25cm}} p.n{{text-indent:0}}
.right{{text-align:right}} .center{{text-align:center}} .b{{font-weight:bold}} .u{{text-decoration:underline}}
.ttd{{margin:20px 0 0 50%;text-align:center}} .ttd .sp{{height:2.3cm}}
ol{{margin:0 0 6px;padding-left:1.8cm}} .tb{{margin-top:22px;font-size:12pt}} .tb ol{{padding-left:.7cm}}
</style></head><body>''']
    if jab_kop:
        img = f'<img src="data:image/png;base64,{logo_b64}" alt="" style="width:2.4cm">' if logo_b64 else ""
        out.append(f'<div class="center" style="margin-bottom:16px">{img}' + "".join(f'<div class="b" style="font-size:14pt">{e(x)}</div>' for x in klines) + "</div>")
    elif klines or alamat:
        lines = "".join(f'<div class="{"l2" if i == len(klines) - 1 else "l1"}">{e(x)}</div>' for i, x in enumerate(klines))
        out.append(f'<div class="kop">{logo}<div class="t">{lines}<div class="a">{e(alamat)}</div><div class="a">{e(kontak)}</div></div></div>')
    isi = L.get("isi") or []
    rinci = "".join(f'<tr><td>{e(r.get("label"))}</td><td>:</td><td>{e(r.get("nilai"))}</td></tr>' for r in (L.get("rincian") or []))
    rinci = f'<table class="r">{rinci}</table>' if rinci else ""
    if lay == "surat":
        out.append(f'<div class="right">{e(L.get("tanggal"))}</div>')
        out.append('<table class="m">' + "".join(f'<tr><td>{k}</td><td>:</td><td>{e(L.get(v) or "-")}</td></tr>' for k, v in
                                               (("Nomor", "nomor"), ("Sifat", "sifat"), ("Lampiran", "lampiran"), ("Hal", "hal"))) + "</table>")
        out.append('<div style="margin:14px 0 14px">' + "<br>".join(e(x) for x in (L.get("kepada") or [])) + "</div>")
        if isi:
            out.append(f"<p>{e(isi[0])}</p>")
        out.append(rinci)
        out += [f"<p>{e(x)}</p>" for x in isi[1:]]
    elif lay == "nota":
        out.append('<div class="center b">NOTA DINAS</div>')
        rows = (("Yth.", L.get("kepada_nota") or " ".join(L.get("kepada") or [])), ("Dari", L.get("dari")), ("Tembusan", ", ".join(clean_tembusan(L)) or "-"),
                ("Tanggal", L.get("tanggal")), ("Nomor", L.get("nomor")), ("Sifat", L.get("sifat") or "Biasa"), ("Lampiran", L.get("lampiran") or "-"), ("Hal", L.get("hal")))
        out.append('<table class="m" style="border-bottom:1px solid #000;width:100%;margin-bottom:10px">' + "".join(f'<tr><td style="width:3cm">{k}</td><td>:</td><td>{e(v)}</td></tr>' for k, v in rows) + "</table>")
        out += [f"<p>{e(x)}</p>" for x in isi]
        out.append(rinci)
    else:
        out.append(f'<div class="center b u">{JUDUL.get(L.get("jenis"), "SURAT")}</div><div class="center">NOMOR {e(L.get("nomor"))}</div>')
        if L.get("jenis") == "surat_edaran":
            out.append(f'<div class="center" style="margin-top:6px">TENTANG</div><div class="center b">{e((L.get("hal") or "").upper())}</div>')
        if L.get("dasar"):
            out.append('<p class="n" style="margin-top:12px">Dasar :</p><ol>' + "".join(f"<li>{e(x)}</li>" for x in L["dasar"]) + "</ol>")
        if L.get("jenis") == "surat_tugas":
            out.append('<div class="center b" style="margin:10px 0">MEMBERI TUGAS</div><p class="n">Kepada :</p>' + rinci)
            if L.get("untuk"):
                out.append('<p class="n">Untuk :</p><ol>' + "".join(f"<li>{e(x)}</li>" for x in L["untuk"]) + "</ol>")
            out += [f"<p>{e(x)}</p>" for x in isi]
        else:
            out.append('<div style="height:10px"></div>')
            if isi:
                out.append(f"<p>{e(isi[0])}</p>")
            out.append(rinci)
            out += [f"<p>{e(x)}</p>" for x in isi[1:]]
    if L.get("penutup"):
        out.append(f'<p>{e(L["penutup"])}</p>')
    sign = f'<div>{e(L.get("tanggal"))}</div>' if lay != "surat" else ""
    jl = "".join(f'<div class="b">{e(x)}</div>' for x in t["lines"])
    out.append(f'<div class="ttd">{sign}{jl}<div class="sp"></div>'
               f'<div class="b{" u" if t["underline"] else ""}">{e(t["nama"])}</div><div>{e(t["pangkat"])}</div>{"<div>NIP. " + e(t["nip"]) + "</div>" if t["nip"] else ""}</div>')
    tb = clean_tembusan(L)
    if tb and lay != "nota":
        out.append('<div class="tb">Tembusan:<ol>' + "".join(f"<li>{e(x)}</li>" for x in tb) + "</ol></div>")
    out.append("</body></html>")
    return "".join(out)


def to_pdf(html_text):
    fd, tmp = tempfile.mkstemp(suffix=".html")
    os.close(fd)
    Path(tmp).write_text(html_text, encoding="utf-8")
    out = tmp[:-5] + ".pdf"
    try:
        subprocess.run([render.chrome(), "--headless=new", "--disable-gpu", "--no-sandbox", "--no-pdf-header-footer",
                        "--print-to-pdf-no-header", f"--print-to-pdf={out}", "file://" + tmp], capture_output=True, timeout=120)
        return Path(out).read_bytes()
    finally:
        for f in (tmp, out):
            if os.path.exists(f):
                os.remove(f)


# ---------------------------------------------------------------- DOCX
def _x(s):
    return html.escape(str(s or ""), quote=False)


def _run(text, b=False, u=False, sz=24):
    return (f'<w:r><w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/>{"<w:b/>" if b else ""}{"<w:u w:val=\"single\"/>" if u else ""}'
            f'<w:sz w:val="{sz}"/></w:rPr><w:t xml:space="preserve">{_x(text)}</w:t></w:r>')


def _p(text="", align=None, b=False, u=False, sz=24, first=0, left=0, after=80, border=False, runs=None):
    ppr = f'<w:spacing w:after="{after}" w:line="360" w:lineRule="auto"/>'
    if align:
        ppr += f'<w:jc w:val="{align}"/>'
    if first or left:
        ppr += f'<w:ind w:left="{left}" w:firstLine="{first}"/>'
    if border:
        ppr += '<w:pBdr><w:bottom w:val="double" w:sz="12" w:space="4" w:color="000000"/></w:pBdr>'
    return f"<w:p><w:pPr>{ppr}</w:pPr>{runs if runs is not None else _run(text, b, u, sz)}</w:p>"


def _tbl(rows, widths, left=0):
    grid = "".join(f'<w:gridCol w:w="{w}"/>' for w in widths)
    trs = "".join("<w:tr>" + "".join(f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/></w:tcPr>{_p(c, after=0)}</w:tc>' for c, w in zip(r, widths)) + "</w:tr>" for r in rows)
    return (f'<w:tbl><w:tblPr><w:tblW w:w="{sum(widths)}" w:type="dxa"/><w:tblInd w:w="{left}" w:type="dxa"/><w:tblBorders>'
            + "".join(f'<w:{k} w:val="nil"/>' for k in ("top", "left", "bottom", "right", "insideH", "insideV"))
            + f'</w:tblBorders><w:tblLayout w:type="fixed"/></w:tblPr><w:tblGrid>{grid}</w:tblGrid>{trs}</w:tbl>')


def to_docx(L, kop):
    lay, t, B = layout(L), ttd_of(L, kop), []
    klines, alamat, kontak = kop_lines(kop)
    if kop.get("jenis") in ("jab", "kepala_daerah"):
        B += [_p(x, "center", True, sz=28, after=0) for x in klines]
        B.append(_p(after=200))
    else:
        for i, line in enumerate(klines):
            B.append(_p(line, "center", True, sz=30 if i == len(klines) - 1 else 28, after=0))
        if alamat or kontak:
            B.append(_p(alamat, "center", sz=20, after=0))
            B.append(_p(kontak, "center", sz=20, after=200, border=True))
    isi = L.get("isi") or []
    rinci = [(r.get("label"), ":", r.get("nilai")) for r in (L.get("rincian") or [])]
    para = lambda s: _p(s, "both", first=709)
    if lay == "surat":
        B.append(_p(L.get("tanggal"), "right"))
        B.append(_tbl([(k, ":", L.get(v) or "-") for k, v in (("Nomor", "nomor"), ("Sifat", "sifat"), ("Lampiran", "lampiran"), ("Hal", "hal"))], [1300, 250, 6000]))
        B.append(_p(after=0))
        B += [_p(x, after=0) for x in (L.get("kepada") or [])]
        B.append(_p(after=120))
        if isi:
            B.append(para(isi[0]))
        if rinci:
            B.append(_tbl(rinci, [2200, 250, 5000], 709))
        B += [para(x) for x in isi[1:]]
    elif lay == "nota":
        B.append(_p("NOTA DINAS", "center", True))
        B.append(_tbl([("Yth.", ":", L.get("kepada_nota") or " ".join(L.get("kepada") or [])), ("Dari", ":", L.get("dari")),
                       ("Tembusan", ":", ", ".join(clean_tembusan(L)) or "-"), ("Tanggal", ":", L.get("tanggal")), ("Nomor", ":", L.get("nomor")),
                       ("Sifat", ":", L.get("sifat") or "Biasa"), ("Lampiran", ":", L.get("lampiran") or "-"), ("Hal", ":", L.get("hal"))], [1700, 250, 6000]))
        B.append(_p(border=True, after=200))
        B += [para(x) for x in isi]
        if rinci:
            B.append(_tbl(rinci, [2200, 250, 5000], 709))
    else:
        B.append(_p(JUDUL.get(L.get("jenis"), "SURAT"), "center", True, True, after=0))
        B.append(_p("NOMOR " + str(L.get("nomor") or ""), "center"))
        if L.get("jenis") == "surat_edaran":
            B.append(_p("TENTANG", "center", after=0))
            B.append(_p((L.get("hal") or "").upper(), "center", True))
        if L.get("dasar"):
            B.append(_p("Dasar :", after=0))
            B += [_p(f"{i + 1}. {x}", "both", left=709) for i, x in enumerate(L["dasar"])]
        if L.get("jenis") == "surat_tugas":
            B.append(_p("MEMBERI TUGAS", "center", True))
            B.append(_p("Kepada :", after=0))
            if rinci:
                B.append(_tbl(rinci, [2200, 250, 5000], 709))
            if L.get("untuk"):
                B.append(_p("Untuk :", after=0))
                B += [_p(f"{i + 1}. {x}", "both", left=709) for i, x in enumerate(L["untuk"])]
            B += [para(x) for x in isi]
        else:
            if isi:
                B.append(para(isi[0]))
            if rinci:
                B.append(_tbl(rinci, [2200, 250, 5000], 709))
            B += [para(x) for x in isi[1:]]
    if L.get("penutup"):
        B.append(para(L["penutup"]))
    B.append(_p(after=200))
    if lay != "surat":
        B.append(_p(L.get("tanggal"), "center", left=4500, after=0))
    for i, x in enumerate(t["lines"]):
        B.append(_p(x, "center", True, left=4500, after=1200 if i == len(t["lines"]) - 1 else 0))
    B.append(_p(t["nama"], "center", True, t["underline"], left=4500, after=0))
    if t["pangkat"]:
        B.append(_p(t["pangkat"], "center", left=4500, after=0))
    if t["nip"]:
        B.append(_p("NIP. " + t["nip"], "center", left=4500, after=0))
    tb = clean_tembusan(L)
    if tb and lay != "nota":
        B.append(_p(after=200))
        B.append(_p("Tembusan:", after=0))
        B += [_p(f"{i + 1}. {x}", after=0) for i, x in enumerate(tb)]
    ns = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
    sect = ('<w:sectPr><w:headerReference w:type="default" r:id="rIdH1"/><w:headerReference w:type="first" r:id="rIdH2"/>'
            '<w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1417" w:left="1701" w:header="567" w:footer="567" w:gutter="0"/>'
            '<w:titlePg/></w:sectPr>')
    doc = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {ns}><w:body>{"".join(B)}{sect}</w:body></w:document>'
    page = ('<w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial"/><w:sz w:val="24"/></w:rPr><w:fldChar w:fldCharType="begin"/></w:r>'
            '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>2</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>')
    hdr = lambda body: f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:hdr {ns}>{body}</w:hdr>'
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                               '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
                               '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                               '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
                               '<Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>'
                               '<Override PartName="/word/header2.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/></Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                       '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        "word/_rels/document.xml.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                        '<Relationship Id="rIdS" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
                                        '<Relationship Id="rIdH1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/>'
                                        '<Relationship Id="rIdH2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header2.xml"/></Relationships>',
        "word/styles.xml": f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:styles {ns}><w:docDefaults><w:rPrDefault><w:rPr>'
                           '<w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/><w:sz w:val="24"/><w:lang w:val="id-ID"/></w:rPr></w:rPrDefault></w:docDefaults></w:styles>',
        "word/document.xml": doc,
        "word/header1.xml": hdr(page),
        "word/header2.xml": hdr("<w:p/>"),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for k, v in files.items():
            z.writestr(k, v)
    return buf.getvalue()


def docx_text(data):
    """Ambil teks dari surat masuk berformat .docx."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml = z.read("word/document.xml").decode("utf-8", "ignore")
    paras = []
    for p in re.split(r"</w:p>", xml):
        t = "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", p))
        if t.strip():
            paras.append(html.unescape(t))
    return "\n".join(paras)
