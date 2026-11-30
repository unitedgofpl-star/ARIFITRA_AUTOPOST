"""Bot Telegram "Kantor ASN Go Digital" — memerintah tim AI dari HP.

Berjalan di GitHub Actions (gratis untuk repo publik) dengan long polling
selama RUN_SECONDS, lalu dijadwalkan ulang setiap 5 menit. Hanya merespons
pemilik (TELEGRAM_OWNER_ID). Tanpa pip install.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import urllib.parse
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bot"))
sys.path.insert(0, str(ROOT / "scripts"))
import brain  # noqa: E402
import render  # noqa: E402
import publish  # noqa: E402
import naskah  # noqa: E402
import seal  # noqa: E402

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
OWNER = os.environ.get("TELEGRAM_OWNER_ID", "").strip()
RUN_SECONDS = int(os.environ.get("RUN_SECONDS", "280"))
REPO = os.environ.get("GITHUB_REPOSITORY", "pemilik/repo")
APP_URL = os.environ.get("NASKAH_APP_URL", "").strip()
PAGES = os.environ.get("PAGES_URL", "").strip() or f"https://{REPO.split('/')[0].lower()}.github.io/{REPO.split('/')[-1]}/"
DRAFTS, QUEUE, STATE = ROOT / "drafts", ROOT / "queue", ROOT / "state"
WIT = brain.WIT
API = f"https://api.telegram.org/bot{TOKEN}/"

# ---------------- Telegram ----------------

def _multipart(fields, files):
    b = uuid.uuid4().hex
    out = []
    for k, v in fields.items():
        out += [f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n".encode(), str(v).encode(), b"\r\n"]
    for k, f in files.items():
        name, data, ctype = (f + ("image/jpeg",))[:3]
        out += [f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"; filename=\"{name}\"\r\nContent-Type: {ctype}\r\n\r\n".encode(), data, b"\r\n"]
    out.append(f"--{b}--\r\n".encode())
    return b"".join(out), f"multipart/form-data; boundary={b}"


def tg(method, params=None, files=None, timeout=60):
    params = params or {}
    if files:
        body, ctype = _multipart(params, files)
    else:
        body, ctype = json.dumps(params).encode(), "application/json"
    req = urllib.request.Request(API + method, data=body, headers={"content-type": ctype}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode()).get("result")
    except urllib.error.HTTPError as e:
        print("Telegram", method, e.code, e.read().decode(errors="replace")[:300])
        return None


def send(text, kb=None, chat=None, rk=None):
    chat = chat or OWNER
    text = text or "(kosong)"
    chunks = [text[i:i + 3900] for i in range(0, len(text), 3900)]
    for i, c in enumerate(chunks):
        p = {"chat_id": chat, "text": c, "disable_web_page_preview": True}
        kb = [r for r in (kb or []) if r]
        if kb and i == len(chunks) - 1:
            p["reply_markup"] = {"inline_keyboard": kb}
        elif rk and i == len(chunks) - 1:
            p["reply_markup"] = rk
        tg("sendMessage", p)


def send_album(paths, caption):
    media, files = [], {}
    for i, p in enumerate(paths):
        files[f"f{i}"] = (p.name, p.read_bytes())
        m = {"type": "photo", "media": f"attach://f{i}"}
        if i == 0:
            m["caption"] = caption[:1000]
        media.append(m)
    tg("sendMediaGroup", {"chat_id": OWNER, "media": json.dumps(media)}, files, timeout=120)


def send_photo(path, caption="", kb=None):
    params = {"chat_id": OWNER, "caption": caption[:1000]}
    if kb:
        params["reply_markup"] = json.dumps({"inline_keyboard": [r for r in kb if r]})
    return tg("sendPhoto", params, files={"photo": (Path(path).name, Path(path).read_bytes(), "image/jpeg")})


def send_doc(name, data, ctype, caption=""):
    tg("sendDocument", {"chat_id": OWNER, "caption": caption[:1000]}, {"document": (name, data, ctype)}, timeout=120)


def file_bytes(file_id):
    f = tg("getFile", {"file_id": file_id})
    if not f:
        return None
    with urllib.request.urlopen(f"https://api.telegram.org/file/bot{TOKEN}/{f['file_path']}", timeout=60) as r:
        return r.read()

# ---------------- kantor (status untuk monitor 3D) ----------------

OFFICE_P = STATE / "office.json"
office = json.loads(OFFICE_P.read_text(encoding="utf-8")) if OFFICE_P.exists() else {"agents": {}, "log": []}
dirty = False


def now_wit():
    return datetime.now(WIT)


def setag(ids, state, text=""):
    global dirty
    for i in ids:
        office["agents"][i] = {"state": state, "text": text, "at": now_wit().isoformat(timespec="minutes")}
    dirty = True


def log(text):
    global dirty
    office["log"] = ([{"at": now_wit().strftime("%d/%m %H:%M"), "text": text}] + office.get("log", []))[:30]
    dirty = True


def listing():
    q = []
    for d in sorted(QUEUE.glob("*/post.json")):
        post = json.loads(d.read_text(encoding="utf-8"))
        st = json.loads((d.parent / "status.json").read_text(encoding="utf-8")) if (d.parent / "status.json").exists() else {}
        done = [k for k, v in st.items() if v.get("id")]
        err = [k for k, v in st.items() if v.get("error")]
        q.append({"folder": d.parent.name, "publish_at": post.get("publish_at", ""), "topic": post.get("topic", ""),
                  "status": "terbit" if done and not err else "gagal sebagian" if err else "terjadwal", "done": done})
    dr = []
    for d in sorted(DRAFTS.glob("*/meta.json")):
        m = json.loads(d.read_text(encoding="utf-8"))
        dr.append({"id": d.parent.name, "topic": m.get("topik", ""), "at": m.get("at", "")})
    return q, dr


def flush(msg="Status kantor"):
    global dirty
    lama = (now_wit() - timedelta(hours=3)).isoformat(timespec="minutes")
    for a in office["agents"].values():
        if a.get("state") == "done" and a.get("at", "") < lama:
            a.update(state="idle", text="Siaga")
    q, dr = listing()
    office.update({"updated": now_wit().isoformat(timespec="seconds"), "queue": q[-20:], "drafts": dr})
    try:
        import autopilot
        office["jadwal"] = autopilot.jadwal_data()
    except Exception as e:  # noqa: BLE001
        print("jadwal:", e)
    STATE.mkdir(exist_ok=True)
    OFFICE_P.write_text(json.dumps(office, indent=1, ensure_ascii=False), encoding="utf-8")
    dirty = False
    git_sync(msg)


def git_sync(msg):
    if os.environ.get("NO_GIT") == "1":
        return
    sh = lambda *a: subprocess.run(list(a), cwd=ROOT, capture_output=True, text=True)
    sh("git", "add", "-A", *[d for d in ("drafts", "queue", "state") if (ROOT / d).exists()])
    if sh("git", "diff", "--cached", "--quiet").returncode == 0:
        return
    sh("git", "commit", "-m", msg)
    for _ in range(3):
        sh("git", "pull", "--rebase", "--autostash")
        if sh("git", "push").returncode == 0:
            return
        time.sleep(3)
    print("git push gagal")


# ---------------- naskah dinas (Ayu) ----------------

KOP_P, LOGO_P = STATE / "kop.enc", STATE / "logo.enc"
KOP_KEYS = ["jenis", "b1", "b2", "b3", "alamat", "telp", "faks", "laman", "email", "kodepos", "tempat", "unit", "pola",
            "mode", "an", "mid", "jabatan", "nama", "pangkat", "nip", "garis_bawah"]
KOP_ALIAS = {"pemda": "b1", "instansi": "b2", "kota": "tempat", "kontak": "telp", "telepon": "telp", "faksimile": "faks", "posel": "email",
             "pos_el": "email", "kode_pos": "kodepos", "kode_unit": "unit", "baris1": "b1", "baris2": "b2", "baris3": "b3"}
KOP_DEFAULT = {"jenis": "opd", "b1": "PEMERINTAH KABUPATEN ....", "b2": "NAMA PERANGKAT DAERAH", "b3": "", "alamat": "Jalan ....",
               "telp": "", "faks": "", "laman": "", "email": "", "kodepos": "", "tempat": "....", "unit": "....", "pola": "",
               "mode": "def", "an": "", "mid": "", "jabatan": "KEPALA ....", "nama": "....", "pangkat": "", "nip": "", "garis_bawah": "ya"}
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def load_kop():
    if KOP_P.exists():
        try:
            return {**KOP_DEFAULT, **json.loads(seal.unseal(KOP_P.read_text()).decode())}
        except Exception as e:
            print("kop tidak terbaca:", e)
    return dict(KOP_DEFAULT)


def load_logo():
    if LOGO_P.exists():
        try:
            return seal.unseal(LOGO_P.read_text()).decode()
        except Exception:
            return None
    return None


def kop_text(k):
    return "\n".join(f"{x}: {k.get(x) or '-'}" for x in KOP_KEYS)


def import_profil(data):
    """Impor profil dari tombol 'Ekspor profil (.json)' di Generator Naskah Dinas (pemetaan longgar)."""
    import base64
    raw = json.loads(data.decode("utf-8-sig"))
    if isinstance(raw, dict) and isinstance(raw.get("profiles"), list):
        raw = raw["profiles"]
    if isinstance(raw, list):
        raw = raw[0] if raw else {}
    flat = {}

    def walk(o, pre=""):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, f"{pre}{k}.".lower())
        elif isinstance(o, (str, int, float)):
            flat[pre[:-1]] = str(o)
    walk(raw)
    k = load_kop()
    rules = [("type", "jenis"), ("jenis", "jenis"), ("b1", "b1"), ("b2", "b2"), ("b3", "b3"), ("alamat", "alamat"), ("telp", "telp"),
             ("faks", "faks"), ("laman", "laman"), ("email", "email"), ("kodepos", "kodepos"), ("tempat", "tempat"), ("unit", "unit"),
             ("pola", "pola"), ("underline", "garis_bawah")]
    sign_rules = [("mode", "mode"), ("an", "an"), ("mid", "mid"), ("jab", "jabatan"), ("nama", "nama"), ("pangkat", "pangkat"), ("nip", "nip")]
    got = []
    for path, val in flat.items():
        leaf = path.split(".")[-1].replace("p_", "").replace("s_", "")
        signish = any(x in path for x in ("sign", "ttd", "s_"))
        for src, dst in (sign_rules if signish else rules):
            if leaf == src or leaf.endswith("_" + src):
                if dst == "garis_bawah":
                    val = "ya" if val.lower() in ("true", "1", "ya") else "tidak"
                k[dst] = val
                got.append(dst)
        if "logo" in leaf and val.startswith("data:image"):
            LOGO_P.write_text(seal.seal(val.split(",", 1)[1]))
            got.append("logo")
    if not got:
        raise ValueError("File JSON ini tidak terbaca sebagai profil Generator Naskah Dinas.")
    KOP_P.write_text(seal.seal(json.dumps(k, ensure_ascii=False)))
    return k, sorted(set(got))


def cmd_kop(args, m):
    global dirty
    doc = m.get("document") or {}
    if doc and ((doc.get("file_name") or "").lower().endswith(".json") or doc.get("mime_type") == "application/json"):
        k, got = import_profil(file_bytes(doc["file_id"]))
        dirty = True
        flush("Impor profil kop (terenkripsi)")
        return send("Profil dari Generator Naskah Dinas berhasil diimpor (" + ", ".join(got) + ").\n\n" + kop_text(k)
                    + "\n\nPeriksa isinya. Bagian yang belum pas bisa diubah dengan /kop nama_isian: nilai")
    ph = m.get("photo")
    if ph:
        import base64
        LOGO_P.write_text(seal.seal(base64.b64encode(file_bytes(ph[-1]["file_id"])).decode()))
        dirty = True
        flush("Simpan logo kop (terenkripsi)")
        return send("Logo kop tersimpan (terenkripsi). Logo dipakai di PDF; di Word, sisipkan logo sendiri bila perlu.")
    pairs = re.findall(r"^\s*(\w+)\s*[:=]\s*(.+?)\s*$", args, re.M)
    if not pairs:
        return send("Kop surat saat ini:\n\n" + kop_text(load_kop()) + "\n\nCARA TERCEPAT: di Generator Naskah Dinas, buka tab Instansi & Kop → Ekspor profil (.json), "
                    "lalu kirim file .json itu ke chat ini dengan keterangan /kop.\n\nAtau isi manual, satu baris satu isian:\n"
                    "/kop\njenis: opd\nb1: PEMERINTAH KABUPATEN KEPULAUAN YAPEN\nb2: DINAS PEMBERDAYAAN MASYARAKAT KAMPUNG\n"
                    "alamat: Jalan ...., Serui, Papua\ntelp: ....\nemail: ....\ntempat: Serui\nunit: DPMK\n"
                    "jabatan: KEPALA DINAS PEMBERDAYAAN MASYARAKAT KAMPUNG\nnama: ....\npangkat: Pembina Utama Muda\nnip: ....\n\n"
                    "jenis: opd (logo kiri) / jab (kepala daerah, lambang di tengah) / desa. mode: def / an / anub / plt / plh. "
                    "Logo: kirim gambar logo dengan keterangan /kop. Data kop disimpan terenkripsi.")
    k = load_kop()
    for key, val in pairs:
        key = KOP_ALIAS.get(key.lower(), key.lower())
        if key in KOP_KEYS:
            k[key] = "" if val.strip() == "-" else val.strip()
    KOP_P.write_text(seal.seal(json.dumps(k, ensure_ascii=False)))
    dirty = True
    flush("Simpan kop surat (terenkripsi)")
    send("Kop surat diperbarui:\n\n" + kop_text(k))


def kirim_naskah(L):
    kop = load_kop()
    kode, nama_kode = brain.pilih_kode(L)
    L["nomor"] = naskah.nomor_dari(kop, kode, now_wit().year)
    L["sifat"], L["lampiran"] = L.get("sifat") or "Biasa", L.get("lampiran") or "-"
    L["kode_klasifikasi_saran"] = f"{kode} — {nama_kode}" if kode else "belum ditemukan, isi manual"
    if not L.get("tanggal") or "...." in str(L.get("tanggal")):
        L["tanggal"] = f"{kop.get('tempat') or '....'}, {now_wit().day} {brain.BULAN[now_wit().month - 1]} {now_wit().year}"
    pdf = naskah.to_pdf(naskah.to_html(L, kop, load_logo()))
    docx = naskah.to_docx(L, kop)
    jenis = naskah.NAMA_JENIS.get(L.get("jenis"), "Naskah Dinas")
    cek = "\n".join("• " + c for c in (L.get("catatan_cek") or [])) or "• Nomor surat dan kode klasifikasi"
    ring = f"\nRingkasan surat masuk: {L['ringkasan_surat_masuk']}\n" if L.get("ringkasan_surat_masuk") else ""
    send(f"Ayu · Sekretaris Naskah Dinas\n\nDraf {jenis} siap.\nHal: {L.get('hal') or '-'}\nNomor: {L.get('nomor') or '-'}\n"
         f"Kode klasifikasi (dipilih dari 2.988 kode Permendagri 83/2022): {L.get('kode_klasifikasi_saran')}\n{ring}\nWajib dicek sebelum ditandatangani:\n{cek}"
         + ("\n\nKop masih contoh. Atur sekali dengan /kop supaya surat berikutnya langsung memakai kop instansi Anda." if kop.get("b2") == KOP_DEFAULT["b2"] else ""))
    base = f"{slug(L.get('hal') or jenis)}-{now_wit().strftime('%d%m-%H%M')}"
    send_doc(base + ".docx", docx, DOCX, "Word — siap disunting")
    send_doc(base + ".pdf", pdf, "application/pdf", "PDF — pratinjau")


def cmd_surat(brief):
    if not brief.strip():
        return send("Tulis brief setelah /surat, contoh:\n/surat undangan rapat koordinasi penyaluran Dana Kampung tahap II untuk 20 kepala kampung, "
                    "hari Kamis 4 Desember jam 09.00 WIT di aula kantor, ditandatangani Kepala Dinas")
    send("Ayu mulai menyusun naskah dinas…")
    setag(["ayu"], "on", "Menyusun naskah"); flush("Ayu bekerja")
    L = brain.naskah_baru(brief, load_kop())
    kirim_naskah(L)
    setag(["ayu"], "done", "Naskah siap"); log("Ayu menyusun naskah dinas")


def surat_masuk(msg):
    """Ambil berkas surat dari pesan: (files untuk model, teks docx, nama)."""
    doc, ph = msg.get("document"), msg.get("photo")
    if ph:
        return [("image/jpeg", file_bytes(ph[-1]["file_id"]))], "", "foto surat"
    if doc:
        mime, name = doc.get("mime_type") or "", doc.get("file_name") or "surat"
        if (doc.get("file_size") or 0) > 19_000_000:
            raise ValueError("Berkas lebih dari 20 MB; Telegram tidak mengizinkan bot mengunduhnya. Kirim versi yang lebih kecil atau foto halamannya.")
        data = file_bytes(doc["file_id"])
        if mime == "application/pdf" or name.lower().endswith(".pdf"):
            return [("application/pdf", data)], "", name
        if mime == DOCX or name.lower().endswith(".docx"):
            return [], naskah.docx_text(data), name
        if mime in ("image/jpeg", "image/png", "image/webp"):
            return [(mime, data)], "", name
        raise ValueError("Format belum didukung. Kirim PDF, Word (.docx), atau foto/gambar surat. File .doc lama: simpan dulu sebagai .docx atau PDF.")
    return None, "", ""


def cmd_balas(instruksi, m):
    src = m if (m.get("document") or m.get("photo")) else (m.get("reply_to_message") or {})
    files, teks, name = surat_masuk(src)
    if files is None:
        return send("Kirim surat yang mau dibalas (PDF, Word, atau foto) ke chat ini. Boleh tambahkan arahan di keterangan berkas, misalnya:\n"
                    "\"setujui permohonan, narasumber dari Bidang Pemerintahan Kampung\"\n\nAtau balas (reply) berkas yang sudah terkirim dengan /balas arahan.")
    send(f"Ayu membaca {name} dan menyusun surat balasan…")
    setag(["ayu"], "on", "Membaca surat masuk"); flush("Ayu bekerja")
    L = brain.naskah_balas(instruksi, load_kop(), files=files, teks=teks)
    kirim_naskah(L)
    setag(["ayu"], "done", "Balasan siap"); log("Ayu menyusun surat balasan")

# ---------------- pekerjaan ----------------

def slug(s):
    s = re.sub(r"[^a-z0-9]+", "-", (s or "konten").lower()).strip("-")
    return s[:40] or "konten"


def next_slot(hhmm):
    m = re.match(r"(\d{1,2})[.:](\d{2})", hhmm or "")
    h, mi = (int(m.group(1)), int(m.group(2))) if m else (7, 30)
    t = now_wit().replace(hour=h % 24, minute=mi, second=0, microsecond=0)
    while t < now_wit() + timedelta(minutes=30):
        t += timedelta(days=1)
    return t


def draft_dir(did):
    d = DRAFTS / did
    if not (d / "meta.json").exists():
        raise ValueError(f"Draf {did} tidak ditemukan. Lihat /antrean.")
    return d


def present(did):
    d = draft_dir(did)
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    caps = json.loads((d / "caps.json").read_text(encoding="utf-8"))
    send_album(sorted(d.glob("slide-*.jpg")), f"Draf {did}: {meta.get('topik', '')}")
    slot = datetime.fromisoformat(meta["jadwal"]) if meta.get("jadwal") else next_slot(caps.get("jam"))
    cek = "\n".join(f"• {c.get('butir', '')}" + (f" — {c.get('catatan')}" if c.get("catatan") else "") for c in caps.get("cek", []))
    send(f"INSTAGRAM\n{caps.get('ig', '')}\n\n— — —\nTHREADS\n{caps.get('threads', '')}\n\n— — —\nFACEBOOK\n{caps.get('fb', '')}\n\n— — —\nKomentar pertama: {caps.get('first', '')}")
    send(f"Cek fakta Bu Ratna:\n{cek or '• Tidak ada catatan'}\n\nSaran tayang: {slot.strftime('%d/%m %H:%M')} WIT.\n"
         f"Ubah jadwal: /setuju {did} 2026-12-01 19:30\nRevisi: /revisi {did} <instruksi>",
         kb=[[{"text": f"Setujui · {slot.strftime('%d/%m %H:%M')}", "callback_data": f"ok:{did}"},
              {"text": "Terbitkan sekarang", "callback_data": f"now:{did}"}],
             [{"text": "Buang draf", "callback_data": f"del:{did}"}]])


def produce(args, bahan, photo, when=None, auto=False):
    pilar, produk, words = "auto", "auto", []
    for i, w in enumerate(args.split()):
        lw = w.lower()
        if i == 0 and lw in ("desa", "kampung"):
            pilar = "desa"
        elif i == 0 and lw in ("ai", "asn", "naskah"):
            pilar = lw
        elif lw.startswith("jual:"):
            produk = {"naskah": "naskah", "cat": "cat", "tidak": "none"}.get(lw[5:], "auto")
        else:
            words.append(w)
    ide = " ".join(words)
    did = now_wit().strftime("%m%d-%H%M")
    d = DRAFTS / did
    if d.exists():
        did += "b"
        d = DRAFTS / did
    for a in brain.AGENTS:
        office["agents"][a] = {"state": "idle", "text": "Siaga"}
    if not auto:
        send(f"Rapat produksi dimulai (draf {did}). Bagas & Nadia meriset{' dari bahan Anda' if bahan else ''}…")
    setag(["bagas", "nadia"], "on", "Meriset topik"); log(f"Produksi {did} dimulai"); flush("Produksi dimulai")
    res = brain.research(pilar, ide, bahan)
    setag(["bagas", "nadia"], "done", "Riset selesai"); setag(["rizky", "ratna"], "on", "Menulis naskah"); flush("Riset selesai")
    deck = brain.write_deck(res, sell=produk != "none")
    setag(["rizky", "ratna"], "done", "Naskah siap"); setag(["dewi"], "on", "Menata slide")
    d.mkdir(parents=True, exist_ok=True)
    if photo:
        (d / "cover.jpg").write_bytes(photo)
    render.render(deck, d, photo)
    setag(["dewi"], "done", "Desain siap"); setag(["yoga", "laras", "fajar", "hendra", "maya"], "on", "Menulis caption"); flush("Desain siap")
    caps = brain.captions(res, deck, produk)
    for name, obj in (("research", res), ("deck", deck), ("caps", caps)):
        (d / f"{name}.json").write_text(json.dumps(obj, indent=1, ensure_ascii=False), encoding="utf-8")
    (d / "meta.json").write_text(json.dumps({"topik": res.get("topik", ""), "pilar": deck.get("pilar"), "produk": produk, "at": now_wit().isoformat(timespec="minutes"), "jadwal": when.isoformat(timespec="minutes") if when else ""}, ensure_ascii=False), encoding="utf-8")
    setag(["yoga", "laras", "fajar", "hendra", "maya"], "done", "Caption siap"); setag(["ratna", "sinta"], "done", "Menunggu persetujuan")
    log(f"Draf {did} siap: {res.get('topik', '')}"); flush(f"Draf {did}")
    if not auto:
        present(did)
    return did


def revise(did, instr):
    d = draft_dir(did)
    res = json.loads((d / "research.json").read_text(encoding="utf-8"))
    old = json.loads((d / "deck.json").read_text(encoding="utf-8"))
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    send(f"Rizky & Dewi merevisi draf {did}…")
    setag(["rizky", "dewi"], "on", "Merevisi"); flush("Revisi dimulai")
    deck = brain.write_deck(res, sell=meta.get("produk") != "none", revisi=instr, old=old)
    photo = (d / "cover.jpg").read_bytes() if (d / "cover.jpg").exists() else None
    render.render(deck, d, photo)
    caps = brain.captions(res, deck, meta.get("produk", "auto"))
    (d / "deck.json").write_text(json.dumps(deck, indent=1, ensure_ascii=False), encoding="utf-8")
    (d / "caps.json").write_text(json.dumps(caps, indent=1, ensure_ascii=False), encoding="utf-8")
    setag(["rizky", "dewi"], "done", "Revisi siap"); log(f"Draf {did} direvisi"); flush(f"Revisi {did}")
    present(did)


def approve(did, when=None, quiet=False):
    d = draft_dir(did)
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    caps = json.loads((d / "caps.json").read_text(encoding="utf-8"))
    when = when or (datetime.fromisoformat(meta["jadwal"]) if meta.get("jadwal") else next_slot(caps.get("jam")))
    folder = QUEUE / f"{when.strftime('%Y-%m-%d_%H%M')}_{slug(meta.get('topik'))}"
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(1, 6):
        shutil.copy(d / f"slide-{i}.jpg", folder / f"slide-{i}.jpg")
    post = {"publish_at": when.isoformat(timespec="seconds"), "topic": meta.get("topik", ""),
            "platforms": {"instagram": True, "threads": True, "facebook_page": True},
            "caption_instagram": caps.get("ig", ""), "caption_threads": caps.get("threads", ""), "caption_facebook": caps.get("fb", ""),
            "first_comment": caps.get("first", ""), "alt_text": caps.get("alt", []), "images": [f"slide-{i}.jpg" for i in range(1, 6)]}
    (folder / "post.json").write_text(json.dumps(post, indent=2, ensure_ascii=False), encoding="utf-8")
    shutil.rmtree(d)
    setag(["sinta"], "done", f"Terjadwal {when.strftime('%d/%m %H:%M')}"); log(f"Disetujui: {meta.get('topik', '')} → {when.strftime('%d/%m %H:%M')} WIT")
    flush(f"Jadwalkan {folder.name}")
    if not quiet:
        send(f"Masuk antrean terbit: {brain.tgl(when, True)} WIT\nFolder: {folder.name}\nBatalkan sebelum tayang: /batal {folder.name}")
    return folder


def parse_when(parts):
    if parts and parts[0].lower() == "sekarang":
        return now_wit()
    txt = " ".join(parts)
    m = re.search(r"(\d{4}-\d{2}-\d{2})\s+(\d{1,2})[.:](\d{2})", txt)
    if m:
        return datetime.strptime(m.group(1), "%Y-%m-%d").replace(hour=int(m.group(2)), minute=int(m.group(3)), tzinfo=WIT)
    m = re.search(r"(\d{1,2})[.:](\d{2})", txt)
    return next_slot(m.group(0)) if m else None


def dispatch(workflow, inputs=None):
    tok = os.environ.get("GITHUB_TOKEN", "").strip()
    if not tok:
        raise RuntimeError("GITHUB_TOKEN tidak tersedia")
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/actions/workflows/{workflow}/dispatches",
                                 data=json.dumps({"ref": "main", "inputs": inputs or {}}).encode(), method="POST",
                                 headers={"authorization": f"Bearer {tok}", "accept": "application/vnd.github+json", "content-type": "application/json"})
    urllib.request.urlopen(req, timeout=30)


def run_publish(manual=False):
    """Bot tidak memposting sendiri (mencegah posting ganda); ia memanggil workflow Robot Posting."""
    tok = os.environ.get("GITHUB_TOKEN", "").strip()
    if not tok:
        if manual:
            send("GITHUB_TOKEN tidak tersedia; jalankan Robot Posting dari tab Actions.")
        return
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/actions/workflows/publish.yml/dispatches",
                                 data=json.dumps({"ref": "main", "inputs": {"dry_run": "0"}}).encode(), method="POST",
                                 headers={"authorization": f"Bearer {tok}", "accept": "application/vnd.github+json", "content-type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=30)
        setag(["yoga", "laras", "fajar"], "on", "Menerbitkan")
        if manual:
            send("Robot posting dijalankan. Hasilnya dikirim ke sini dalam ±1–2 menit.")
    except urllib.error.HTTPError as e:
        send(f"Gagal menjalankan Robot Posting (kode {e.code}). Pastikan telegram.yml punya izin actions: write.")

COMMANDS = [
    ("menu", "Tampilkan menu tombol"),
    ("produksi", "Buat carousel: /produksi desa|asn|naskah|ai topik"),
    ("jadwal", "Jadwal posting hari ini & besok"),
    ("autopilot", "Atur 6 posting otomatis/hari"),
    ("antrean", "Lihat draf & jadwal terbit"),
    ("setuju", "Setujui draf: /setuju ID [jam]"),
    ("revisi", "Revisi draf: /revisi ID instruksi"),
    ("buang", "Hapus draf: /buang ID"),
    ("batal", "Batalkan jadwal: /batal FOLDER"),
    ("terbitkan", "Jalankan robot posting sekarang"),
    ("surat", "Ayu: buat naskah dinas dari brief"),
    ("balas", "Ayu: balas surat (kirim PDF/Word/foto)"),
    ("kop", "Atur kop & penandatangan surat"),
    ("aplikasi", "Buka Generator Naskah Dinas di Telegram"),
    ("tugas", "Perintah karyawan: /tugas nama pesan"),
    ("tim", "Daftar karyawan & keahliannya"),
    ("kantor", "Status tim + buka Kantor 3D"),
    ("bantuan", "Panduan lengkap"),
]

BTN = {
    "🎨 Carousel Desa": "prod_desa", "🤖 Carousel AI": "prod_ai", "👔 Carousel ASN": "prod_asn", "📑 Carousel Naskah": "prod_naskah",
    "💡 Ide Konten": "ide", "📋 Antrean": "antrean", "🗓 Jadwal": "jadwal", "🤖 Autopilot": "autopilot",
    "🚀 Terbitkan": "terbitkan", "🏢 Status Kantor": "kantor",
    "💰 Promo Produk": "promo", "📈 Strategi Growth": "growth",
    "👥 Tim": "tim", "❓ Bantuan": "bantuan",
    "📝 Naskah Dinas": "surat", "📨 Balas Surat": "balas", "📄 Generator Naskah": "aplikasi",
}
APP_BTN = {"text": "📄 Generator Naskah", "web_app": {"url": APP_URL}} if APP_URL.startswith("https://") else "📄 Generator Naskah"
KEYBOARD = {"keyboard": [["📝 Naskah Dinas", "📨 Balas Surat"], [APP_BTN], ["🗓 Jadwal", "🤖 Autopilot"], ["🎨 Carousel Desa", "👔 Carousel ASN"], ["📑 Carousel Naskah", "🤖 Carousel AI"], ["💡 Ide Konten", "📋 Antrean"],
                         ["🚀 Terbitkan", "🏢 Status Kantor"], ["💰 Promo Produk", "📈 Strategi Growth"],
                         ["👥 Tim", "❓ Bantuan"]],
            "resize_keyboard": True, "is_persistent": True, "input_field_placeholder": "Ketik perintah atau pilih tombol…"}


def set_menu():
    """Daftarkan perintah ke tombol Menu Telegram (sekali per putaran, ringan)."""
    tg("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in COMMANDS]})
    tg("setChatMenuButton", {"menu_button": {"type": "commands"}})


def show_menu():
    send("Menu Kantor ASN Go Digital\n\nPilih tombol di bawah, atau ketik bebas, misalnya:\n"
         "• buatkan postingan tentang BUMKam, tayang besok jam 07.30\n• setujui\n• terbitkan sekarang",
         rk=KEYBOARD)
    send("Pintasan cepat:", kb=[
        [{"text": "🎨 Carousel Desa", "callback_data": "m:prod_desa"}, {"text": "👔 Carousel ASN", "callback_data": "m:prod_asn"}],
        [{"text": "📑 Carousel Naskah", "callback_data": "m:prod_naskah"}, {"text": "🤖 Carousel AI", "callback_data": "m:prod_ai"}],
        [{"text": "📝 Naskah Dinas", "callback_data": "m:surat"}, {"text": "📨 Balas Surat", "callback_data": "m:balas"}],
        ([{"text": "📄 Buka Generator Naskah Dinas", "web_app": {"url": APP_URL}}] if APP_URL.startswith("https://") else []),
        [{"text": "🗓 Jadwal", "callback_data": "m:jadwal"}, {"text": "🤖 Autopilot", "callback_data": "m:autopilot"}],
        [{"text": "📋 Antrean", "callback_data": "m:antrean"}, {"text": "🚀 Terbitkan", "callback_data": "m:terbitkan"}],
        [{"text": "💡 Ide Konten", "callback_data": "m:ide"}, {"text": "👥 Tim", "callback_data": "m:tim"}],
        [{"text": "🏢 Buka Kantor 3D", "url": PAGES}]])


def buka_aplikasi():
    if not APP_URL.startswith("https://"):
        return send("Generator Naskah Dinas belum dipasang. Unggah aplikasinya ke hosting HTTPS (mis. Cloudflare Pages), "
                    "lalu isi alamatnya di GitHub: Settings → Secrets and variables → Actions → tab Variables → NASKAH_APP_URL.")
    send("📄 Generator Naskah Dinas · ASN Go Digital\n\nTekan tombol di bawah untuk membuka aplikasi di dalam Telegram. "
         "Profil kop & lisensi tersimpan di perangkat ini, terpisah dari browser biasa.",
         kb=[[{"text": "Buka Generator Naskah Dinas", "web_app": {"url": APP_URL}}]])


def team_text():
    return "Tim Kantor Lantai 2 (perintah: /tugas nama pesan)\n\n" + "\n".join(
        f"• {k} — {n}, {r}" for k, (n, r, _) in brain.AGENTS.items())


def menu_action(key):
    if key == "prod_desa":
        return produce("desa", "", None)
    if key == "prod_ai":
        return produce("ai", "", None)
    if key == "prod_asn":
        return produce("asn", "", None)
    if key == "prod_naskah":
        return produce("naskah", "", None)
    if key == "ide":
        return do_task("bagas", "Beri 6 ide carousel minggu ini: 2 tentang regulasi/tata kelola desa-kampung, 2 tentang regulasi ASN, 1 tentang tata naskah dinas, dan 1 tentang AI untuk ASN. Nomori 1-6, satu baris per ide, plus alasan singkat.", None)
    if key == "promo":
        return do_task("hendra", "Tulis 1 caption soft-selling singkat untuk produk ASN Go Digital yang paling cocok minggu ini, siap tempel di Instagram story.", None)
    if key == "growth":
        return do_task("putri", "Beri 5 langkah konkret minggu ini untuk menaikkan follower dan engagement @arifitra_muhammad.", None)
    if key == "antrean":
        return handle_message({"chat": {"id": int(OWNER)}, "text": "/antrean"})
    if key == "jadwal":
        return cmd_jadwal()
    if key == "autopilot":
        return cmd_autopilot("")
    if key == "terbitkan":
        return run_publish(manual=True)
    if key == "kantor":
        return handle_message({"chat": {"id": int(OWNER)}, "text": "/kantor"})
    if key == "tim":
        return send(team_text())
    if key == "surat":
        return send("📝 Naskah Dinas — tulis brief dengan /surat, contoh:\n/surat surat dinas permohonan data profil kampung kepada seluruh Kepala Distrik, batas waktu 10 Desember\n\n"
                    "Ayu akan mengirim draf Word + PDF. Atur kop instansi sekali dengan /kop.")
    if key == "balas":
        return cmd_balas("", {})
    if key == "aplikasi":
        return buka_aplikasi()
    return send(HELP, rk=KEYBOARD)

HELP = """Kantor ASN Go Digital — perintah:

/menu — tampilkan papan tombol (paling mudah)
/tim — daftar karyawan

NASKAH DINAS (Ayu)
/surat brief — buat draf naskah dinas (Word + PDF)
/balas arahan — balas surat: kirim PDF/Word/foto surat, atau reply berkasnya
/kop — atur kop & penandatangan (disimpan terenkripsi)
/aplikasi — buka Generator Naskah Dinas langsung di Telegram

KONTEN

/produksi [desa|asn|naskah|ai] [jual:naskah|cat|tidak] topik
  Tim membuat carousel 5 slide + caption. Balas (reply) sebuah berita/pasal dengan /produksi supaya dijadikan bahan riset. Kirim foto dengan caption /produksi untuk jadi sampul.
/revisi ID instruksi — perbaiki draf
/setuju ID [YYYY-MM-DD HH:MM | HH:MM | sekarang] — masukkan ke antrean terbit
/buang ID — hapus draf
/jadwal — jadwal posting hari ini & besok
/autopilot — status autopilot 6 posting/hari
/autopilot on | off — nyalakan / matikan
/autopilot otomatis — draf langsung dijadwalkan (bisa dibatalkan)
/autopilot tinjau — draf menunggu persetujuan Anda
/autopilot jam 08:00 11:00 13:30 16:30 19:30 21:30 — atur jam tayang
/autopilot produksi 05:00 — jam robot mulai membuat konten
/autopilot jalan — buat konten untuk slot yang masih kosong sekarang
/antrean — lihat draf & jadwal terbit
/batal FOLDER — batalkan jadwal sebelum tayang
/terbitkan — jalankan robot posting sekarang
/tugas NAMA pesan — perintah satu karyawan (sinta, bagas, nadia, rizky, ratna, dewi, yoga, laras, fajar, maya, hendra, putri)
/kantor — status tim + buka kantor 3D

Pesan biasa tanpa perintah dijawab Sinta. Balas (reply) jawaban seorang karyawan untuk melanjutkan obrolan dengannya."""


def handle_message(m):
    text = (m.get("text") or m.get("caption") or "").strip()
    reply = m.get("reply_to_message") or {}
    rtext = (reply.get("text") or reply.get("caption") or "").strip()
    if text in BTN:
        return menu_action(BTN[text])
    d0 = m.get("document") or {}
    if d0 and ((d0.get("file_name") or "").lower().endswith(".json") or d0.get("mime_type") == "application/json"):
        return cmd_kop("", m)
    if (m.get("document") or (m.get("photo") and not text.startswith("/"))) and not text.startswith(("/produksi", "/kop")):
        return cmd_balas(text.replace("/balas", "", 1).strip(), m)
    if not text.startswith("/"):
        ctx = rtext or office.get("last_reply", "")
        if re.search(r"(jadwal|posting|post|terbit|carousel|karosel|caraosel|konten|buat|bikin|produksi|antrean|antrian|draf)", text, re.I):
            it = brain.intent(text, ctx)
            act = it.get("aksi")
            if act == "produksi" and it.get("topik"):
                send(f"Siap. Sinta meneruskan ke tim produksi:\n• Topik: {it['topik']}" + (f"\n• Jadwal diminta: {it['waktu']} WIT" if it.get("waktu") else ""))
                photo = file_bytes((m.get("photo") or [])[-1]["file_id"]) if m.get("photo") else None
                return produce(f"{it.get('pilar') or ''} {it['topik']}", it.get("bahan") or "", photo, parse_when((it.get("waktu") or "").split()))
            if act == "setujui":
                _, dr = listing()
                if not dr:
                    return send("Belum ada draf yang menunggu persetujuan. Minta saja: \"buatkan postingan tentang …\".")
                return approve(dr[-1]["id"], parse_when((it.get("waktu") or "").split()))
            if act == "terbitkan":
                q, dr = listing()
                if dr:
                    return approve(dr[-1]["id"], now_wit()) or run_publish(manual=True)
                return run_publish(manual=True)
            if act == "antrean":
                return cmd_jadwal()
        agent = "sinta"
        for k, (n, r, _) in brain.AGENTS.items():
            if rtext.startswith(f"{n} · "):
                agent = k
        return do_task(agent, text, rtext or None)
    first, _, args = text.partition(" ") if " " in text.split("\n", 1)[0] else text.partition("\n")
    cmd = first.split("@")[0].lower()
    parts = args.split()
    if cmd in ("/start", "/menu"):
        show_menu()
    elif cmd in ("/bantuan", "/help"):
        send(HELP, kb=[[{"text": "Buka Kantor 3D", "url": PAGES}]])
    elif cmd == "/tim":
        send(team_text())
    elif cmd == "/surat":
        cmd_surat(args + (f"\n\nKonteks dari pesan yang dibalas:\n{rtext}" if rtext else ""))
    elif cmd == "/balas":
        cmd_balas(args, m)
    elif cmd == "/kop":
        cmd_kop(args, m)
    elif cmd in ("/aplikasi", "/generator"):
        buka_aplikasi()
    elif cmd == "/id":
        send(f"Chat ID Anda: {m['chat']['id']}")
    elif cmd == "/produksi":
        photo = None
        ph = m.get("photo") or reply.get("photo")
        if ph:
            photo = file_bytes(ph[-1]["file_id"])
        produce(args, rtext if rtext and not reply.get("photo") else "", photo)
    elif cmd == "/revisi":
        if len(parts) < 2:
            return send("Format: /revisi ID instruksi")
        revise(parts[0], args.split(None, 1)[1])
    elif cmd == "/setuju":
        if not parts:
            return send("Format: /setuju ID [YYYY-MM-DD HH:MM | HH:MM | sekarang]")
        approve(parts[0], parse_when(parts[1:]))
    elif cmd == "/buang":
        if parts:
            shutil.rmtree(draft_dir(parts[0])); log(f"Draf {parts[0]} dibuang"); flush("Buang draf"); send("Draf dibuang.")
    elif cmd == "/jadwal":
        cmd_jadwal()
    elif cmd == "/autopilot":
        cmd_autopilot(args)
    elif cmd == "/antrean":
        q, dr = listing()
        lines = ["DRAF menunggu persetujuan:"] + [f"• {d['id']} — {d['topic']}" for d in dr] if dr else ["Tidak ada draf."]
        lines += ["", "ANTREAN TERBIT:"] + ([f"• {x['publish_at'][:16].replace('T', ' ')} — {x['topic']} [{x['status']}]\n  {x['folder']}" for x in q[-15:]] or ["Kosong."])
        send("\n".join(lines))
    elif cmd == "/batal":
        batal(parts[0] if parts else "")
    elif cmd == "/terbitkan":
        run_publish(manual=True)
    elif cmd == "/tugas":
        if not parts or parts[0].lower() not in brain.AGENTS:
            return send("Pilih karyawan: " + ", ".join(brain.AGENTS) + "\nContoh: /tugas hendra tulis promo Simulasi CAT CPNS")
        do_task(parts[0].lower(), args.split(None, 1)[1] if len(parts) > 1 else "Laporkan apa yang bisa kamu kerjakan hari ini.", rtext or None)
    elif cmd == "/kantor":
        lines = [f"{n} ({r}): {office['agents'].get(k, {}).get('text') or 'Siaga'}" for k, (n, r, _) in brain.AGENTS.items()]
        send("Status Kantor Lantai 2\n\n" + "\n".join(lines), kb=[[{"text": "Buka Kantor 3D", "url": PAGES}]])
    else:
        send("Perintah tidak dikenal. Ketik /bantuan.")


def do_task(agent, task, ctx):
    n, r, _ = brain.AGENTS[agent]
    tg("sendChatAction", {"chat_id": OWNER, "action": "typing"})
    setag([agent], "on", "Mengerjakan tugas"); flush(f"{n} bekerja")
    out = brain.agent_task(agent, task, ctx)
    office["last_reply"] = f"{n}: {out}"[:3000]
    setag([agent], "done", "Tugas selesai"); log(f"{n} menyelesaikan tugas")
    send(f"{n} · {r}\n\n{out}")


def batal(prefix):
    hits = [p for p in QUEUE.iterdir() if p.is_dir() and prefix and p.name.startswith(prefix)] if QUEUE.exists() else []
    if len(hits) != 1:
        return send("Folder tidak ditemukan atau ambigu (mungkin sudah dibatalkan). Lihat /jadwal.")
    st = hits[0] / "status.json"
    if st.exists() and any(v.get("id") for v in json.loads(st.read_text(encoding="utf-8")).values()):
        return send("Sudah terbit di sebagian platform; hapus manual dari aplikasinya.")
    post = json.loads((hits[0] / "post.json").read_text(encoding="utf-8"))
    shutil.rmtree(hits[0]); log(f"Jadwal dibatalkan: {post.get('topic') or hits[0].name}"); flush("Batal jadwal")
    send(f"Jadwal dibatalkan: {post.get('topic', '')}\nSlot ini kosong. Isi lagi dengan /autopilot jalan atau buat manual.")


def lihat(prefix):
    hits = [p for p in QUEUE.iterdir() if p.is_dir() and p.name.startswith(prefix)] if QUEUE.exists() else []
    if len(hits) != 1:
        return send("Postingan tidak ditemukan (mungkin sudah dibatalkan).")
    post = json.loads((hits[0] / "post.json").read_text(encoding="utf-8"))
    send_album(sorted(hits[0].glob("slide-*.jpg")), post.get("topic", ""))
    send(f"INSTAGRAM\n{post.get('caption_instagram', '')}\n\n— — —\nTHREADS\n{post.get('caption_threads', '')}",
         kb=[[{"text": "❌ Batalkan", "callback_data": f"bt:{hits[0].name}"[:64]}]])


def cmd_jadwal():
    import autopilot
    c = autopilot.cfg()
    status = (f"🤖 Autopilot {'AKTIF' if c['aktif'] else 'MATI'} · {len(c['slot'])} posting/hari · mode {c['mode']} · produksi {c['produksi']} WIT")
    send(autopilot.jadwal_teks() + "\n\n" + status,
         kb=[[{"text": "▶️ Isi slot kosong sekarang", "callback_data": "ap:jalan"}],
             [{"text": "⏸ Matikan autopilot" if c["aktif"] else "▶️ Nyalakan autopilot", "callback_data": "ap:off" if c["aktif"] else "ap:on"}],
             [{"text": "🏢 Lihat di Kantor 3D", "url": PAGES}]])


def cmd_autopilot(args):
    import autopilot
    c = autopilot.cfg()
    p = (args or "").split()
    k = p[0].lower() if p else ""
    if k in ("on", "nyala", "aktif", "hidup"):
        c["aktif"] = True
    elif k in ("off", "mati", "stop"):
        c["aktif"] = False
    elif k in ("otomatis", "auto"):
        c["mode"] = "otomatis"
    elif k in ("tinjau", "review", "manual"):
        c["mode"] = "tinjau"
    elif k in ("jam", "slot"):
        jam = [f"{int(a):02d}:{b}" for a, b in re.findall(r"(\d{1,2})[.:](\d{2})", args)]
        if not 1 <= len(jam) <= 12:
            return send("Contoh: /autopilot jam 08:00 11:00 13:30 16:30 19:30 21:30 (1–12 jam, WIT)")
        c["slot"] = sorted(set(jam))
    elif k == "produksi":
        m = re.search(r"(\d{1,2})[.:](\d{2})", args)
        if not m:
            return send("Contoh: /autopilot produksi 05:00")
        c["produksi"] = f"{int(m.group(1)):02d}:{m.group(2)}"
    elif k in ("jalan", "sekarang", "run"):
        try:
            dispatch("autopilot.yml", {"paksa": "1"})
            setag(["sinta"], "on", "Menyiapkan jadwal harian"); flush("Autopilot dijalankan")
            return send("🤖 Autopilot dijalankan. Tim mulai membuat konten untuk slot yang masih kosong; tiap carousel yang selesai dikirim ke sini (±2 menit per carousel).")
        except Exception as e:  # noqa: BLE001
            return send(f"Gagal menjalankan autopilot: {e}\nPastikan file .github/workflows/autopilot.yml sudah diunggah.")
    elif k:
        return send(HELP)
    if k:
        autopilot.simpan(c); log(f"Autopilot diubah: {args}"); flush("Atur autopilot")
    jam = ", ".join(c["slot"])
    send(f"🤖 AUTOPILOT {'AKTIF' if c['aktif'] else 'MATI'}\n\n"
         f"• {len(c['slot'])} carousel per hari, tayang pukul {jam} WIT\n"
         f"• Pilar per hari: 2 Desa/Kampung, 2 Regulasi ASN, 1 Tata Naskah Dinas, 1 AI untuk ASN\n"
         f"• Produksi dimulai pukul {c['produksi']} WIT setiap hari\n"
         f"• Mode {c['mode'].upper()}: " + ("draf langsung masuk jadwal; Anda tetap bisa membatalkan sebelum tayang." if c["mode"] == "otomatis"
                                             else "draf menunggu Anda menekan Setujui.") +
         "\n\nUbah: /autopilot on|off · otomatis|tinjau · jam ... · produksi 05:00 · jalan",
         kb=[[{"text": "⏸ Matikan" if c["aktif"] else "▶️ Nyalakan", "callback_data": "ap:off" if c["aktif"] else "ap:on"},
              {"text": "Mode tinjau" if c["mode"] == "otomatis" else "Mode otomatis", "callback_data": "ap:tinjau" if c["mode"] == "otomatis" else "ap:otomatis"}],
             [{"text": "▶️ Isi slot kosong sekarang", "callback_data": "ap:jalan"}, {"text": "🗓 Jadwal", "callback_data": "m:jadwal"}]])


def handle_callback(cb):
    if str(cb["from"]["id"]) != OWNER:
        return
    tg("answerCallbackQuery", {"callback_query_id": cb["id"]})
    act, _, did = cb.get("data", "").partition(":")
    if act == "m":
        return menu_action(did)
    if act == "ok":
        approve(did)
    elif act == "now":
        approve(did, now_wit()); run_publish(manual=True)
    elif act == "ap":
        cmd_autopilot(did)
    elif act == "bt":
        batal(did)
    elif act == "lh":
        lihat(did)
    elif act == "del":
        shutil.rmtree(draft_dir(did)); log(f"Draf {did} dibuang"); flush("Buang draf"); send("Draf dibuang.")


def segarkan_tombol():
    """Kirim ulang papan tombol bila menunya berubah (Telegram menyimpan papan lama di aplikasi)."""
    import hashlib
    ver = hashlib.md5(json.dumps(KEYBOARD, sort_keys=True).encode()).hexdigest()[:10]
    bp = STATE / "kb.json"
    try:
        old = json.loads(bp.read_text(encoding="utf-8")).get("v") if bp.exists() else ""
    except Exception:  # noqa: BLE001
        old = ""
    if old == ver:
        return
    send("🔄 Menu tombol diperbarui. Tombol baru: 🗓 Jadwal, 🤖 Autopilot, 👔 Carousel ASN, 📑 Carousel Naskah.", rk=KEYBOARD)
    set_menu()
    STATE.mkdir(exist_ok=True)
    bp.write_text(json.dumps({"v": ver}), encoding="utf-8")


def process(u):
    if OWNER and str(((u.get("callback_query") or {}).get("from") or (u.get("message") or {}).get("chat") or {}).get("id", "")) == OWNER:
        try:
            segarkan_tombol()
        except Exception as e:  # noqa: BLE001
            print("segarkan tombol:", e)
    if "callback_query" in u:
        return handle_callback(u["callback_query"])
    m = u.get("message")
    if not m:
        return
    if not OWNER:
        tg("sendMessage", {"chat_id": m["chat"]["id"], "text": f"Bot belum dikunci. Chat ID Anda: {m['chat']['id']}\nSimpan angka ini sebagai secret TELEGRAM_OWNER_ID di GitHub."})
        return
    if str(m["chat"]["id"]) != OWNER:
        return
    handle_message(m)


def safe(u):
    global dirty
    try:
        process(u)
    except Exception as e:
        traceback.print_exc()
        dirty = True
        for a in office["agents"].values():
            if a.get("state") == "on":
                a.update(state="idle", text="Terkendala")
        send(f"Maaf, pekerjaan terhenti: {e}")


def main():
    if not TOKEN:
        sys.exit("TELEGRAM_BOT_TOKEN belum diisi.")
    STATE.mkdir(exist_ok=True)
    set_menu()
    upd = os.environ.get("UPDATE_JSON", "").strip()
    ep = os.environ.get("GITHUB_EVENT_PATH", "")
    if not upd and ep and os.path.exists(ep):
        upd = ((json.load(open(ep, encoding="utf-8")).get("inputs") or {}).get("update") or "").strip()
    if upd.startswith("v1."):
        upd = seal.unseal(upd).decode()
    if upd:  # mode utama: dibangunkan Cloudflare untuk satu pesan
        u = json.loads(upd)
        print("Memproses 1 pesan")
        safe(u)
        if dirty:
            flush()
        git_sync("Kantor: proses pesan Telegram")
        return
    # mode cadangan: long polling (hanya bila webhook Cloudflare belum dipasang)
    me = tg("getMe")
    if not me:
        sys.exit("Token Telegram ditolak. Salin ulang token dari @BotFather ke secret TELEGRAM_BOT_TOKEN.")
    print(f"Bot @{me.get('username')} berjalan (mode polling).")
    bp = STATE / "bot.json"
    st = json.loads(bp.read_text(encoding="utf-8")) if bp.exists() else {"offset": 0}
    end = time.time() + RUN_SECONDS
    while time.time() < end - 8:
        ups = tg("getUpdates", {"offset": st["offset"], "timeout": int(min(25, max(1, end - time.time() - 8))),
                                "allowed_updates": ["message", "callback_query"]}, timeout=40)
        if ups is None:
            print("getUpdates gagal (token salah, atau webhook Cloudflare sudah aktif — itu normal).")
            break
        for u in ups:
            st["offset"] = u["update_id"] + 1
            bp.write_text(json.dumps(st), encoding="utf-8")
            safe(u)
        if dirty:
            flush()
    bp.write_text(json.dumps(st), encoding="utf-8")
    git_sync("Simpan posisi bot")


if __name__ == "__main__":
    main()
