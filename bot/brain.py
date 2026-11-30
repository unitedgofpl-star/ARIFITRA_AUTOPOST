"""Otak tim kantor: prompt yang sama dengan Kantor ASN Go Digital.

Memakai Claude API (ANTHROPIC_API_KEY). Bila kosong, memakai Gemini API
tier gratis (GEMINI_API_KEY) sebagai cadangan tanpa biaya.
"""
import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

WIT = timezone(timedelta(hours=9))

BRIEF = (
    "Konteks merek: akun pribadi Arif Itra Muhammad (Instagram @arifitra_muhammad, Threads @arifitra_muhammad, Facebook). "
    "Arif adalah ASN, pejabat ahli perencanaan program di Dinas Pemberdayaan Masyarakat Kampung (DPMK) Kabupaten Kepulauan Yapen, Papua, "
    "sekaligus konten kreator dan pengusaha digital. Niche: (1) update pemerintahan desa/kampung: regulasi, berita, tata kelola, Dana Desa/ADD, "
    "BUMDes/BUMKam, musyawarah, perencanaan dan keuangan desa; (2) regulasi ASN: manajemen ASN, PPPK, kinerja dan SKP, disiplin, cuti, jabatan fungsional, kenaikan pangkat, gaji dan tunjangan, seleksi CASN; (3) tata naskah dinas: jenis dan format surat dinas, nota dinas, surat edaran, undangan, penomoran, kop, penandatanganan (a.n., u.b., Plt., Plh.), tembusan, kearsipan; (4) AI untuk ASN dan perangkat desa: tools, prompt, cara kerja lebih cepat. "
    "Audiens: ASN daerah, kepala dan perangkat desa/kampung, pendamping desa, pengurus BUMDes, calon ASN. Di Papua desa disebut kampung; tulis "
    "\"desa/kampung\" bila relevan. Produk (brand ASN Go Digital, toko lynk.id/asngodigital, aktivasi via WhatsApp 081389491337): Generator Naskah Dinas "
    "(pembuat surat dinas sesuai tata naskah dinas untuk pemda dan pemerintah desa) dan Simulasi CAT CPNS 2026/2027 (latihan SKD). Aturan wajib: bahasa "
    "Indonesia yang jelas, bersemangat, santun; akurat, jangan mengarang nomor, tahun, atau isi pasal peraturan (bila tidak yakin tulis umum dan masukkan "
    "ke daftar cek); netral politik karena ASN dilarang politik praktis; tidak menyerang instansi atau pejabat; jualan hanya halus dan relevan; tanpa emoji di teks slide."
)

AGENTS = {
    "sinta": ("Sinta", "Resepsionis & Manajer Jadwal", "Kamu mengatur kalender konten, jam tayang, dan antrean terbit."),
    "bagas": ("Bagas", "Analis Regulasi Desa", "Kamu ahli regulasi desa/kampung dan selalu menandai nomor peraturan yang perlu dicek ke JDIH."),
    "nadia": ("Nadia", "Analis Tren AI untuk ASN", "Kamu mengubah perkembangan AI jadi tips praktis untuk ASN dan perangkat desa."),
    "rizky": ("Rizky", "Penulis Naskah Carousel", "Kamu penulis naskah carousel yang tajam: judul kapital yang bikin berhenti scroll, poin singkat, penutup yang mengajak."),
    "ratna": ("Bu Ratna", "Editor & Verifikator Fakta", "Kamu editor senior: memeriksa fakta, ejaan, bahasa baku, netralitas ASN, dan risiko hukum konten."),
    "dewi": ("Dewi", "Desainer Grafis", "Kamu desainer carousel bergaya navy-kuning-merah, tegas dan mudah dibaca di HP."),
    "yoga": ("Yoga", "Manajer Instagram", "Kamu mengelola Instagram: caption, hashtag, Reels, kolaborasi, pertumbuhan follower."),
    "laras": ("Laras", "Manajer Threads", "Kamu mengelola Threads: utas singkat yang memancing diskusi dan balasan."),
    "fajar": ("Fajar", "Manajer Facebook", "Kamu mengelola Facebook, Halaman, dan grup perangkat desa."),
    "maya": ("Maya", "Community Manager", "Kamu membalas komentar dan DM dengan ramah, mengarahkan calon pembeli ke WhatsApp aktivasi."),
    "hendra": ("Hendra", "Sales ASN Go Digital", "Kamu sales produk digital ASN Go Digital: funnel konten ke lynk.id ke WhatsApp, soft-selling, promo."),
    "ayu": ("Ayu", "Sekretaris Naskah Dinas", "Kamu sekretaris yang menyusun naskah dinas sesuai Permendagri 1/2023 (tata naskah dinas) dan kode klasifikasi arsip Permendagri 83/2022, untuk OPD, kepala daerah, dan pemerintah desa/kampung."),
    "putri": ("Putri", "Analis Data & Growth", "Kamu membaca insight (jangkauan, simpan, bagikan, follower) dan memberi keputusan konten berikutnya."),
}

SCHEMA = open(os.path.join(os.path.dirname(__file__), "deck_schema.json"), encoding="utf-8").read()


class Sibuk(RuntimeError):
    """Server AI sedang penuh/limit — boleh dicoba lagi atau pindah model."""


def _post(url, body, headers):
    import time
    for i in range(3):  # coba ulang bila server sibuk
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"content-type": "application/json", **headers}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            msg = f"API {e.code}: {e.read().decode(errors='replace')[:300]}"
            if e.code in (429, 500, 502, 503, 504, 529):
                if i < 2:
                    time.sleep((8, 20)[i])
                    continue
                raise Sibuk(msg) from None
            raise RuntimeError(msg) from None
        except (urllib.error.URLError, TimeoutError) as e:
            if i < 2:
                time.sleep(8)
                continue
            raise Sibuk(f"Jaringan: {e}") from None


def _claude(prompt, big, files, key):
    import base64
    model = os.environ.get("CLAUDE_MODEL_BIG" if big else "CLAUDE_MODEL", "").strip() or "claude-sonnet-5-5"
    content = []
    for mime, data in files:
        b = base64.b64encode(data).decode()
        content.append({"type": "document", "source": {"type": "base64", "media_type": mime, "data": b}} if mime == "application/pdf"
                       else {"type": "image", "source": {"type": "base64", "media_type": mime, "data": b}})
    content.append({"type": "text", "text": prompt})
    r = _post("https://api.anthropic.com/v1/messages",
              {"model": model, "max_tokens": 4000, "messages": [{"role": "user", "content": content}]},
              {"x-api-key": key, "anthropic-version": "2023-06-01"})
    return "".join(b.get("text", "") for b in r.get("content", []))


def _gemini(prompt, want_json, files, gkey):
    import base64
    utama = os.environ.get("GEMINI_MODEL", "").strip() or "gemini-3.5-flash-lite"
    cadangan = [m.strip() for m in os.environ.get("GEMINI_FALLBACK", "gemini-3.5-flash-lite,gemini-3.8-flash,gemini-3.5-flash").split(",") if m.strip()]
    models = list(dict.fromkeys([utama] + cadangan))
    cfg = {"responseMimeType": "application/json"} if want_json else {}
    parts = [{"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode()}} for mime, data in files] + [{"text": prompt}]
    err = None
    for model in models:
        try:
            r = _post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                      {"contents": [{"role": "user", "parts": parts}], "generationConfig": cfg},
                      {"x-goog-api-key": gkey})
            return "".join(p.get("text", "") for p in r["candidates"][0]["content"]["parts"])
        except Sibuk as e:
            err = e
            print("Gemini sibuk, pindah model:", model)
        except RuntimeError as e:
            if "API 404" in str(e) or "API 400" in str(e) and "model" in str(e).lower():
                err = e
                print("Model tidak tersedia:", model)
                continue
            raise
    raise Sibuk(f"Semua model Gemini sedang sibuk ({', '.join(models)}). Coba lagi beberapa menit lagi. Detail: {err}")


def llm(prompt, big=False, want_json=False, files=None):
    """files: daftar (mime, bytes) — PDF atau gambar surat, dibaca langsung oleh model."""
    files = files or []
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    gkey = os.environ.get("GEMINI_API_KEY", "").strip()
    if key:
        try:
            return _claude(prompt, big, files, key)
        except Sibuk:
            if not gkey:
                raise
            print("Claude sibuk, pindah ke Gemini")
    if gkey:
        return _gemini(prompt, want_json, files, gkey)
    raise RuntimeError("Belum ada otak: isi secret ANTHROPIC_API_KEY (Claude) atau GEMINI_API_KEY (gratis).")


def ask_json(prompt, big=False, files=None):
    txt = llm(prompt, big=big, want_json=True, files=files)
    m = re.search(r"\{[\s\S]*\}", txt)
    return json.loads(m.group(0) if m else txt)


HARI = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
BULAN = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober", "November", "Desember"]


def tgl(d, jam=False):
    s = f"{HARI[d.weekday()]}, {d.day} {BULAN[d.month - 1]} {d.year}"
    return s + (d.strftime(" %H:%M") if jam else "")


def today():
    return tgl(datetime.now(WIT))


def research(pilar, ide, bahan):
    pil = {"desa": "pemerintahan desa/kampung", "asn": "regulasi ASN (manajemen ASN, PPPK, kinerja, disiplin, cuti, jabatan, kepegawaian)", "naskah": "tata naskah dinas (format surat dinas, penomoran, penandatanganan, tembusan, kearsipan)", "ai": "AI untuk ASN"}.get(pilar, "pilih yang paling berpotensi menarik engagement hari ini")
    return ask_json(
        f"Kamu tim riset kantor konten (Bagas: analis regulasi desa; Nadia: analis tren AI untuk ASN). {BRIEF}\nHari ini {today()}.\n"
        f"Pilar diminta: {pil}.\nIde dari Direktur: {ide or '(bebas, pilih topik evergreen yang paling dibutuhkan audiens)'}\n"
        f"Bahan riset dari Direktur (jadikan sumber utama bila ada, jangan menambah fakta spesifik di luar ini):\n"
        f"{bahan or '(tidak ada; gunakan pengetahuan umum yang mapan dan hindari angka/nomor yang tidak pasti)'}\n"
        'Balas HANYA JSON: {"pilar":"desa|asn|naskah|ai","topik":"judul topik","sudut":"sudut pandang unik","hook":"kalimat pembuka",'
        '"poin":["5-7 poin isi yang akurat"],"harus_dicek":["klaim/nomor yang wajib dicek sebelum terbit"],"alasan":"kenapa topik ini akan disimpan & dibagikan"}')


def write_deck(res, sell=True, revisi=None, old=None):
    extra = ""
    if revisi and old:
        extra = f"\nIni naskah sebelumnya:\n{json.dumps(old, ensure_ascii=False)}\nRevisi dari Direktur: {revisi}\nPertahankan yang tidak diminta berubah."
    d = ask_json(
        f"Kamu Rizky (penulis naskah carousel) bersama Bu Ratna (editor). {BRIEF}\nRiset tim:\n{json.dumps(res, ensure_ascii=False)}\n"
        "Tulis naskah carousel 5 slide dengan gaya edukasi tegas seperti akun pelatihan desa: judul kapital yang memancing (mis. \"KADES WAJIB PAHAM! ... ITU BERBEDA!\"), "
        "slide 2 daftar 5 poin dengan nomor merah, slide 3 daftar fokus di latar navy, slide 4 perbandingan dua kolom berisi aksi (kata kerja tebal + penjelasan), "
        "slide 5 penutup \"Siapkan\" + kotak pesan pamungkas. "
        + ("Boleh menyinggung produk secara halus hanya di slide 5 box2 bila relevan. " if sell else "Jangan ada jualan di slide. ")
        + "Patuhi batas huruf agar muat di desain. Bahasa baku, tanpa emoji. Isi \"foto\" dengan 5 kata kunci foto stok berbahasa Inggris berupa benda/kegiatan konkret yang sesuai topik tiap slide (mis. BUMDes: village shop, farmer harvest, cash money). Jangan pakai nama orang, tokoh, negara, politik, pemerintah, rapat." + extra +
        f"\nBalas HANYA JSON persis dengan struktur ini (isi semua field, array items persis 5 kecuali left 3 item dan right 4 item):\n{SCHEMA}", big=True)
    if not d.get("cover"):
        raise RuntimeError("Naskah tidak lengkap")
    d["pilar"] = d.get("pilar") or res.get("pilar") or "desa"
    if old:  # pertahankan tata letak & foto kecuali Direktur minta diganti
        low = (revisi or "").lower()
        if not any(k in low for k in ("gaya", "desain", "layout", "tata letak", "tampilan", "variasi")) and old.get("gaya"):
            d["gaya"] = old["gaya"]
        if any(k in low for k in ("foto", "gambar", "image")):
            d.pop("foto_src", None)
        elif old.get("foto_src"):
            d["foto_src"] = old["foto_src"]
            d["foto"] = old.get("foto") or d.get("foto")
    return d


def captions(res, deck, produk="auto"):
    prod = {"auto": "Hendra memilih produk paling relevan (Generator Naskah Dinas untuk topik administrasi/surat/desa, Simulasi CAT CPNS untuk topik karier/CPNS), atau tidak menjual bila tidak cocok.",
            "none": "Jangan menjual produk apa pun.", "naskah": "Sisipkan Generator Naskah Dinas secara halus.",
            "cat": "Sisipkan Simulasi CAT CPNS 2026/2027 secara halus."}.get(produk, "")
    return ask_json(
        f"Kamu tim media sosial: Yoga (Instagram), Laras (Threads), Fajar (Facebook), Hendra (sales), Maya (komunitas), dan Bu Ratna (cek fakta). {BRIEF}\n"
        f"Riset: {json.dumps(res, ensure_ascii=False)}\nNaskah carousel: {json.dumps(deck, ensure_ascii=False)}\nProduk: {prod} "
        "Arahkan pembelian ke lynk.id/asngodigital (link di bio) dan aktivasi lewat WhatsApp 081389491337 hanya bila menjual.\n"
        'Balas HANYA JSON: {"ig":"caption Instagram maks 1800 huruf: baris pertama hook kuat, isi ringkas, ajakan simpan/bagikan/follow @arifitra_muhammad, CTA produk halus bila ada, lalu 8-12 hashtag relevan di akhir",'
        '"threads":"maks 450 huruf, gaya ngobrol, diakhiri pertanyaan pemantik balasan, maks 1 hashtag","fb":"caption Facebook gaya bercerita maks 1100 huruf, sapaan rekan ASN dan perangkat desa/kampung, ajakan bagikan ke grup kantor",'
        '"first":"komentar pertama pemantik diskusi","alt":["5 alt text singkat untuk tiap slide"],"cek":[{"butir":"hal yang harus dicek atau sudah aman","catatan":"saran perbaikan atau sumber pengecekan seperti JDIH"}],"jam":"saran jam tayang WIT format HH:MM"}')


def agent_task(agent_id, task, context=None):
    n, r, d = AGENTS[agent_id]
    ctx = f"\n\nPesan sebelumnya yang dibalas Pak Arif:\n{context}" if context else ""
    return llm(f"Kamu adalah {n}, {r} di Kantor Virtual ASN Go Digital lantai 2, bekerja untuk Pak Arif (Direktur). {d} {BRIEF} "
               "Jawab dalam bahasa Indonesia, ringkas, praktis, langsung bisa dipakai, tanpa basa-basi pembuka. Format untuk Telegram: teks biasa, tanpa tabel markdown. "
               "PENTING: kamu TIDAK bisa membuat, menjadwalkan, atau menerbitkan postingan sendiri, dan jangan pernah mengaku sudah melakukannya. "
               "Bila Pak Arif ingin postingan dibuat/dijadwalkan, katakan cukup ketik misalnya: buatkan postingan tentang <topik> besok jam 07.30 — tim produksi akan mengerjakannya. "
               f"Kamu tidak bisa membuka internet: bila butuh data terbaru, minta Pak Arif menempelkan teks sumbernya. Hari ini {today()}.{ctx}\n\nTugas dari Pak Arif:\n{task}")


def intent(text, ctx=""):
    """Membaca maksud pesan bebas: produksi, setujui, terbitkan, antrean, atau obrolan."""
    now = datetime.now(WIT)
    return ask_json(
        f"Kamu Sinta, resepsionis kantor konten. Hari ini {tgl(now, True)} WIT.\n"
        f"Konteks pesan sebelumnya (mis. daftar ide dari rekan):\n{ctx[:2500] or '(tidak ada)'}\n\nPesan Pak Arif: {text}\n\n"
        "Tentukan maksudnya. aksi:\n- produksi: minta dibuatkan/dijadwalkan postingan atau carousel baru (termasuk dari ide nomor sekian di konteks).\n"
        "- setujui: menyetujui draf yang sudah ada. - terbitkan: minta draf terakhir diterbitkan sekarang.\n- antrean: tanya jadwal/antrean. - obrolan: selain itu.\n"
        "Untuk produksi, isi topik selengkap mungkin (salin judul ide dari konteks bila merujuk nomor). Bila ada beberapa ide diminta, ambil yang pertama disebut.\n"
        "waktu: tanggal-jam tayang yang diminta dalam format YYYY-MM-DD HH:MM (zona WIT), atau 'sekarang', atau kosong bila tidak disebut. 'pagi' tanpa jam = 07:30, 'sore' = 16:30, 'malam' = 19:30.\n"
        'Balas HANYA JSON: {"aksi":"produksi|setujui|terbitkan|antrean|obrolan","pilar":"desa|asn|naskah|ai|","topik":"","waktu":""}')


NASKAH_RULES = (
    "Pedoman: tata naskah dinas Permendagri 1/2023 dan klasifikasi arsip Permendagri 83/2022. Bahasa Indonesia baku, santun, ringkas, kalimat efektif. "
    "Jenis yang tersedia: surat_dinas, undangan, nota_dinas, surat_tugas, surat_edaran, surat_keterangan, surat_pengantar, spmt. "
    "Jangan mengarang nomor surat: tulis pola dengan titik-titik, mis. '000.1.2/....../DPMK/2026', dengan bagian depan berupa SARAN kode klasifikasi. "
    "Jangan mengarang nama orang, NIP, nomor peraturan, tanggal rapat, atau angka anggaran yang tidak ada di brief/surat masuk: pakai '....' sebagai isian. "
    "Tembusan tidak memuat kata 'arsip' maupun 'sebagai laporan'. Penandatangan kepala daerah tanpa NIP. "
    "Kewenangan penandatangan (ttd.mode): def (pejabat definitif), an (atas nama: isi ttd.an, mis. 'Bupati Kepulauan Yapen'), "
    "anub (a.n. ... u.b.: isi ttd.an dan ttd.mid, mis. 'Sekretaris Daerah'), plt, plh — pakai def kecuali brief menyebut lain. Isi kepada dengan pola: ['Yth. <jabatan tujuan>', 'di', '<tempat>']. "
    "Untuk undangan isi 'rincian' dengan Hari/Tanggal, Waktu, Tempat, Acara. Untuk surat tugas isi 'dasar', 'rincian' (Nama, NIP, Pangkat/Golongan, Jabatan), dan 'untuk'. "
    "Untuk nota dinas isi 'kepada_nota' dan 'dari'. Tanggal surat: '<tempat dari data instansi>, <tanggal hari ini, nama bulan ditulis huruf>'."
)
NASKAH_SCHEMA = (
    '{"jenis":"surat_dinas|undangan|nota_dinas|surat_tugas|surat_edaran|surat_keterangan|surat_pengantar|spmt",'
    '"kata_kunci_klasifikasi":["2-4 kata kunci pokok surat untuk mencari kode klasifikasi arsip, mis. rapat, dana desa, cuti"],"sifat":"Biasa|Segera|Penting|Rahasia","lampiran":"-","hal":"",'
    '"tanggal":"","kepada":["Yth. ...","di","..."],"kepada_nota":"","dari":"","dasar":[],"isi":["paragraf pembuka","paragraf isi"],'
    '"rincian":[{"label":"","nilai":""}],"untuk":[],"penutup":"Demikian ...","tembusan":[],'
    '"ttd":{"mode":"def","an":"","mid":"","jabatan":"","nama":"","pangkat":"","nip":""},"ringkasan_surat_masuk":"","catatan_cek":["hal yang wajib dicek/dilengkapi sebelum ditandatangani"]}'
)


def _kop_ctx(kop):
    return ("Data instansi pengirim: " + json.dumps({k: v for k, v in kop.items() if k != "logo"}, ensure_ascii=False)
            + ". Pakai jabatan penandatangan ini kecuali brief meminta lain.")


def naskah_baru(brief, kop):
    now = datetime.now(WIT)
    return ask_json(
        f"Kamu Ayu, Sekretaris Naskah Dinas. {NASKAH_RULES}\n{_kop_ctx(kop)}\nHari ini {tgl(now)}.\n"
        f"Brief dari Pak Arif:\n{brief}\n\nSusun draf naskah dinas yang paling tepat untuk brief ini. Balas HANYA JSON:\n{NASKAH_SCHEMA}", big=True)


def naskah_balas(instruksi, kop, files=None, teks=""):
    now = datetime.now(WIT)
    return ask_json(
        f"Kamu Ayu, Sekretaris Naskah Dinas. {NASKAH_RULES}\n{_kop_ctx(kop)}\nHari ini {tgl(now)}.\n"
        "Terlampir SURAT MASUK. Baca seluruhnya: identifikasi pengirim, nomor, tanggal, hal, dan apa yang diminta. "
        "Lalu susun SURAT BALASAN dari instansi kami yang menanggapi semua permintaannya, dengan paragraf pembuka pola "
        "'Menindaklanjuti surat Bapak/Ibu/Saudara Nomor ... tanggal ... hal ..., dengan hormat kami sampaikan ...'. "
        "Tujukan balasan kepada pengirim surat masuk. Isi 'ringkasan_surat_masuk' dalam 2-3 kalimat.\n"
        + (f"Teks surat masuk:\n{teks[:12000]}\n" if teks else "")
        + f"Arahan Pak Arif untuk isi balasan: {instruksi or '(tidak ada; tanggapi secara wajar dan positif sesuai kewenangan instansi, dengan isian .... bila perlu keputusan pimpinan)'}\n"
        f"Balas HANYA JSON:\n{NASKAH_SCHEMA}", big=True, files=files)


# ---------------- kode klasifikasi arsip (Permendagri 83/2022, 2.988 kode) ----------------
KKA = json.load(open(os.path.join(os.path.dirname(__file__), "kka.json"), encoding="utf-8"))
KKA_MAP = dict((k, n) for k, n in KKA)
_STOP = set("dan atau yang untuk dari dengan pada dalam kepada surat dinas tentang hal perihal kami bapak saudara mohon tahun nomor serta oleh atas".split())


def kka_cari(teks, n=30):
    toks = [t for t in re.findall(r"[a-z0-9]+", (teks or "").lower()) if len(t) >= 4 and t not in _STOP]
    if not toks:
        return []
    scored = []
    for kode, nama in KKA:
        low = nama.lower()
        sc = sum(2 if re.search(r"\b" + re.escape(t), low) else 0 for t in toks)
        if sc:
            scored.append((sc + kode.count(".") * 0.3, kode, nama))
    scored.sort(key=lambda x: -x[0])
    return [(k, nm) for _, k, nm in scored[:n]]


def _skor(nama, toks):
    low = nama.lower()
    return sum(2 if re.search(r"\b" + re.escape(t), low) else 0 for t in toks)


def pilih_kode(L):
    """Pilih kode klasifikasi dari daftar resmi (2 tahap: kelompok → kode). Kembalikan (kode, nama) atau (None, None)."""
    kws = [k for k in (L.get("kata_kunci_klasifikasi") or []) if k]
    ringkas = f"Hal: {L.get('hal')}. Kata kunci: {', '.join(kws)}. Isi: {' '.join(L.get('isi') or [])[:600]}"
    toks = [t for t in re.findall(r"[a-z0-9]+", (" ".join(kws) + " " + (L.get("hal") or "")).lower()) if len(t) >= 4 and t not in _STOP]
    heads = [(k, n) for k, n in KKA if k.count(".") <= 1]
    try:
        r = ask_json("Klasifikasi arsip Permendagri 83/2022. Pilih 1-2 KELOMPOK yang paling sesuai untuk surat ini.\n"
                     f"{ringkas}\n\nKelompok:\n" + "\n".join(f"{k} | {n}" for k, n in heads)
                     + '\n\nBalas HANYA JSON: {"kelompok":["kode kelompok"]}')
        groups = [g for g in (r.get("kelompok") or []) if g in KKA_MAP][:2]
    except Exception as e:
        print("pilih kelompok gagal:", e)
        groups = []
    cands, seen = [], set()
    for g in groups:
        kids = [(k, n) for k, n in KKA if k.startswith(g + ".")]
        kids.sort(key=lambda kn: -_skor(kn[1], toks))
        for c in kids[:40]:
            if c[0] not in seen:
                seen.add(c[0]); cands.append(c)
    for c in kka_cari(" ".join(kws) + " " + (L.get("hal") or ""), 15):
        if c[0] not in seen:
            seen.add(c[0]); cands.append(c)
    if not cands:
        return None, None
    daftar = "\n".join(f"{k} | {nm[:140]}" for k, nm in cands)
    try:
        r = ask_json("Pilih SATU kode klasifikasi arsip (Permendagri 83/2022) yang paling tepat untuk surat ini, HANYA dari daftar kandidat. "
                     f"Pilih kode serinci mungkin yang sesuai pokok masalah surat (bukan sekadar jenis kegiatannya).\n{ringkas}\n\nKandidat:\n{daftar}\n\n"
                     'Balas HANYA JSON: {"kode":"kode persis dari daftar","alasan":"satu kalimat"}')
        k = str(r.get("kode", "")).strip()
        if k in KKA_MAP:
            return k, KKA_MAP[k]
    except Exception as e:
        print("pilih kode gagal:", e)
    return cands[0]
