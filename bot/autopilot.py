"""Autopilot kantor: 6 carousel per hari + papan jadwal.

python bot/autopilot.py cek          dipanggil Robot Posting tiap 15 menit; membangunkan
                                     workflow Autopilot sekali sehari pada jam produksi
python bot/autopilot.py jalan [1]    membuat konten untuk slot yang masih kosong
                                     (1 = dipaksa dari Telegram /autopilot jalan)
Pengaturan tersimpan di state/autopilot.json (diubah lewat /autopilot di Telegram).
"""
import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import brain  # noqa: E402

WIT = brain.WIT
ROOT = Path(__file__).resolve().parent.parent
STATE, QUEUE, DRAFTS = ROOT / "state", ROOT / "queue", ROOT / "drafts"
CFG_P = STATE / "autopilot.json"
DEFAULT = {
    "aktif": True,
    "mode": "otomatis",  # otomatis = langsung dijadwalkan; tinjau = menunggu /setuju
    "slot": ["08:00", "11:00", "13:30", "16:30", "19:30", "21:30"],  # WIT (= 06:00 … 19:30 WIB)
    "produksi": "05:00",
    "terakhir": "",
}
# variasi format agar 6 postingan sehari tidak seragam
FORMAT = ["tips praktis langkah demi langkah", "kesalahan yang sering terjadi dan cara menghindarinya", "checklist siap pakai",
          "mitos vs fakta", "studi kasus/contoh nyata di kampung atau kantor", "panduan singkat regulasi/aturan main",
          "perbandingan cara lama vs cara baru", "template/format yang bisa langsung ditiru"]
# komposisi 6 posting/hari: 2 desa, 2 regulasi ASN, 1 tata naskah dinas, 1 AI (urutan bergeser tiap hari)
PILAR = ["desa", "asn", "naskah", "desa", "asn", "ai"]
LABEL = {"desa": "Desa/Kampung", "asn": "Regulasi ASN", "naskah": "Tata Naskah Dinas", "ai": "AI untuk ASN"}
HARI_SINGKAT = ["Sen", "Sel", "Rab", "Kam", "Jum", "Sab", "Min"]


def now():
    return datetime.now(WIT)


def cfg():
    c = dict(DEFAULT)
    if CFG_P.exists():
        try:
            c.update(json.loads(CFG_P.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001
            pass
    return c


def simpan(c):
    STATE.mkdir(exist_ok=True)
    CFG_P.write_text(json.dumps(c, indent=1, ensure_ascii=False), encoding="utf-8")


def slot_dt(tanggal, hhmm):
    h, m = map(int, hhmm.split(":"))
    return datetime(tanggal.year, tanggal.month, tanggal.day, h, m, tzinfo=WIT)


# ---------------- data jadwal ----------------

def _queue():
    out = []
    for p in sorted(QUEUE.glob("*/post.json")):
        try:
            post = json.loads(p.read_text(encoding="utf-8"))
            at = datetime.fromisoformat(post["publish_at"])
        except Exception:  # noqa: BLE001
            continue
        st = {}
        if (p.parent / "status.json").exists():
            try:
                st = json.loads((p.parent / "status.json").read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                pass
        done = [k for k, v in st.items() if v.get("id")]
        err = [k for k, v in st.items() if v.get("error")]
        status = "terbit" if done and not err else "sebagian" if done else "gagal" if err else "terjadwal"
        out.append({"at": at.astimezone(WIT), "topik": post.get("topic", ""), "status": status, "folder": p.parent.name})
    return out


def _drafts():
    out = []
    for p in sorted(DRAFTS.glob("*/meta.json")):
        try:
            m = json.loads(p.read_text(encoding="utf-8"))
            if m.get("jadwal"):
                out.append({"at": datetime.fromisoformat(m["jadwal"]).astimezone(WIT), "topik": m.get("topik", ""),
                            "status": "draf", "id": p.parent.name, "pilar": m.get("pilar", "")})
        except Exception:  # noqa: BLE001
            continue
    return out


def hari(tanggal, c=None):
    """Daftar item jadwal untuk satu tanggal: konten nyata + slot autopilot yang masih kosong."""
    c = c or cfg()
    items = [x for x in _queue() + _drafts() if x["at"].date() == tanggal]
    isi = {x["at"].strftime("%H:%M") for x in items}
    if c["aktif"]:
        for j in c["slot"]:
            if j not in isi:
                items.append({"at": slot_dt(tanggal, j), "topik": "", "status": "kosong"})
    return sorted(items, key=lambda x: x["at"])


def jadwal_data():
    """Untuk office.json → papan jadwal di Kantor 3D."""
    c, t = cfg(), now().date()
    out = []
    for d in (t, t + timedelta(days=1)):
        out.append({"tanggal": d.isoformat(), "label": brain.tgl(datetime(d.year, d.month, d.day)),
                    "items": [{"jam": x["at"].strftime("%H:%M"), "topik": x["topik"], "status": x["status"],
                               "folder": x.get("folder", ""), "id": x.get("id", "")} for x in hari(d, c)]})
    return {"hari": out, "autopilot": {k: c[k] for k in ("aktif", "mode", "slot", "produksi")}}


IKON = {"terbit": "✅", "sebagian": "⚠️", "gagal": "❌", "terjadwal": "⏳", "draf": "📝", "kosong": "▫️"}


def jadwal_teks():
    c, n = cfg(), now()
    blok = []
    for d, judul in ((n.date(), "HARI INI"), (n.date() + timedelta(days=1), "BESOK")):
        rows = []
        for x in hari(d, c):
            st = x["status"]
            if st == "terjadwal" and x["at"] < n - timedelta(minutes=20):
                st_txt = "menunggu robot"
            else:
                st_txt = {"terbit": "terbit", "sebagian": "terbit sebagian", "gagal": "gagal, dicoba lagi", "terjadwal": "terjadwal",
                          "draf": "draf, perlu disetujui", "kosong": f"slot kosong · dibuat pukul {c['produksi']}"}[st]
            rows.append(f"{IKON[st]} {x['at'].strftime('%H:%M')}  {x['topik'] or '—'}\n      ({st_txt})")
        blok.append(f"🗓 {judul} — {brain.tgl(datetime(d.year, d.month, d.day))}\n" + ("\n".join(rows) or "Belum ada jadwal."))
    return "\n\n".join(blok)


# ---------------- produksi ----------------

def _hindari():
    batas = (now() - timedelta(days=30)).date()
    t = [x["topik"] for x in _queue() + _drafts() if x["topik"] and x["at"].date() >= batas]
    return t[-40:]


def jalan(paksa=False):
    import telegram_bot as tb  # memakai fungsi produksi, persetujuan & Telegram yang sama
    c, n = cfg(), now()
    if not paksa and (not c["aktif"] or c.get("terakhir") == n.date().isoformat()):
        print("Autopilot: tidak ada tugas hari ini.")
        return
    target = n.date()
    sisa = [j for j in c["slot"] if slot_dt(target, j) > n + timedelta(minutes=40)]
    if not sisa:
        target = target + timedelta(days=1)
        sisa = list(c["slot"])
    terisi = {x["at"].strftime("%H:%M") for x in _queue() + _drafts() if x["at"].date() == target}
    kosong = [j for j in sisa if j not in terisi]
    c["terakhir"] = target.isoformat() if target > n.date() else n.date().isoformat()
    simpan(c)
    tb.setag(["sinta"], "on", "Menyusun jadwal harian"); tb.log(f"Autopilot: {len(kosong)} slot untuk {target:%d/%m}"); tb.flush("Autopilot mulai")
    if not kosong:
        tb.setag(["sinta"], "done", "Jadwal sudah penuh"); tb.flush("Autopilot: penuh")
        if paksa:
            tb.send("Semua slot sudah terisi. Lihat /jadwal.")
        return
    tb.send(f"🤖 Autopilot mulai: tim menyiapkan {len(kosong)} carousel untuk {brain.tgl(datetime(target.year, target.month, target.day))} "
            f"(tayang {', '.join(kosong)} WIT). Tiap carousel yang selesai dikirim ke sini.")
    hindari, urut = _hindari(), c["slot"]
    hasil = []
    for j in kosong:
        i = urut.index(j) if j in urut else len(hasil)
        pilar = PILAR[(i + target.toordinal()) % len(PILAR)]
        jual = "auto" if i % 3 == 2 else "tidak"  # 2 dari 6 posting menyisipkan promosi produk
        fmt = FORMAT[(target.toordinal() + i) % len(FORMAT)]
        ide = (f"Format konten: {fmt}. Pilih topik BARU yang berbeda dari yang sudah dibuat: "
               + "; ".join(hindari[-25:]) if hindari else f"Format konten: {fmt}.")
        when = slot_dt(target, j)
        try:
            did = tb.produce(f"{pilar} jual:{jual} {ide}", "", None, when=when, auto=True)
            meta = json.loads((DRAFTS / did / "meta.json").read_text(encoding="utf-8"))
            topik = meta.get("topik", "")
            hindari.append(topik)
            label = LABEL[pilar]
            if c["mode"] == "otomatis":
                folder = tb.approve(did, when, quiet=True)
                tb.send_photo(folder / "slide-1.jpg", f"⏳ {j} WIT · {label}\n{topik}\n\nTerjadwal otomatis. Batalkan bila tidak cocok.",
                              kb=[[{"text": "👀 Lihat 5 slide & caption", "callback_data": f"lh:{folder.name}"[:64]},
                                   {"text": "❌ Batalkan", "callback_data": f"bt:{folder.name}"[:64]}]])
            else:
                tb.present(did)
            hasil.append((j, topik, True))
        except Exception as e:  # noqa: BLE001
            print("Autopilot gagal di slot", j, e)
            hasil.append((j, str(e)[:150], False))
            tb.send(f"⚠️ Slot {j} gagal dibuat: {str(e)[:300]}\nCoba lagi nanti dengan /autopilot jalan.")
    ok = sum(1 for h in hasil if h[2])
    tb.setag(["sinta"], "done", f"{ok} konten terjadwal"); tb.log(f"Autopilot selesai: {ok}/{len(kosong)} carousel"); tb.flush("Autopilot selesai")
    tb.send(f"✅ Autopilot selesai: {ok} dari {len(kosong)} carousel siap.\n\n" + jadwal_teks(),
            kb=[[{"text": "🏢 Lihat di Kantor 3D", "url": tb.PAGES}]])


def cek():
    c, n = cfg(), now()
    if not c["aktif"] or c.get("terakhir", "") >= n.date().isoformat() or n.strftime("%H:%M") < c["produksi"]:
        print("Autopilot: belum waktunya.")
        return
    tok, repo = os.environ.get("GITHUB_TOKEN", ""), os.environ.get("GITHUB_REPOSITORY", "")
    if not (tok and repo):
        print("GITHUB_TOKEN/GITHUB_REPOSITORY kosong")
        return
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/actions/workflows/autopilot.yml/dispatches",
                                 data=json.dumps({"ref": "main", "inputs": {"paksa": "0"}}).encode(), method="POST",
                                 headers={"authorization": f"Bearer {tok}", "accept": "application/vnd.github+json", "content-type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=30)
        print("Autopilot dibangunkan.")
    except Exception as e:  # noqa: BLE001
        print("Gagal membangunkan autopilot:", e)


if __name__ == "__main__":
    a = sys.argv[1:] or ["cek"]
    if a[0] == "jalan":
        jalan(paksa=len(a) > 1 and a[1] == "1")
    else:
        cek()
