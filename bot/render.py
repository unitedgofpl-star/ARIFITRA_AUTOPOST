"""Merender naskah carousel (deck JSON) menjadi 5 JPG memakai Chrome headless.

- Tiap slide memakai foto yang relevan. Urutan sumber: Pexels (secret
  PEXELS_API_KEY), Pixabay (secret PIXABAY_API_KEY, gratis), lalu
  Openverse (gratis tanpa kunci, foto berlisensi CC). Bila keduanya gagal, slide
  tetap jadi dengan ilustrasi bawaan.
- Tata letak tiap slide dipilih acak dari beberapa variasi (deck["gaya"]),
  sehingga setiap postingan terlihat berbeda tetapi identitasnya sama.
- Logo ASN Go Digital diambil dari renderer/logo.png dan logo-white.png.
Tanpa pip install: memakai Google Chrome yang sudah ada di runner.
"""
import base64
import json
import os
import random
import shutil
import subprocess
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TPL = ROOT / "renderer" / "render.html"
NVAR = [3, 2, 3, 2, 2]  # jumlah variasi tata letak per slide
UA = {"User-Agent": "ASNGoDigital-Kantor/1.0 (+https://www.instagram.com/arifitra_muhammad/)"}
CADANGAN = {
    "desa": ["indonesia village", "rice field", "traditional market", "documents calculator", "village road"],
    "ai": ["laptop desk", "artificial intelligence", "office laptop", "data computer screen", "smartphone hand"],
    "asn": ["office worker desk", "employee uniform", "office team", "signing document", "calendar planning"],
    "naskah": ["official letter", "stamp document", "signing document", "filing cabinet", "paper documents desk"],
}
# foto yang tidak boleh dipakai: tokoh, politik, perang, berita
TABU = set("""president presiden zelensky zelenskyy ukraine ukrainian russia putin trump biden obama jokowi prabowo minister menteri
politician politics political parliament senate congress election campaign rally protest demonstration war army military soldier
troops weapon gun tank bomb refugee summit diplomat embassy ambassador nato united nations conference press portrait celebrity
king queen prince royal pope church mosque police crime prison funeral flag nude sexy bikini""".split())
STOP = {"and", "the", "of", "in", "a", "for", "with", "on", "to"}


def _kata(t):
    return {w for w in "".join(ch.lower() if ch.isalnum() else " " for ch in (t or "")).split() if len(w) > 2}


def _cocok(q, teks):
    """True bila foto relevan dengan kata kunci dan bebas tema terlarang."""
    w = _kata(teks)
    if w & TABU:
        return False
    qq = _kata(q) - STOP
    return not qq or bool(w & qq) or any(a in b or b in a for a in qq for b in w if len(a) > 3 and len(b) > 3)


def chrome():
    for c in (os.environ.get("CHROME_BIN"), "google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        if c and shutil.which(c):
            return shutil.which(c)
    raise RuntimeError("Chrome tidak ditemukan. Set CHROME_BIN.")


def _get(url, headers=None, limit=9_000_000, timeout=15):
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(limit + 1)
        if len(data) > limit:
            raise ValueError("terlalu besar")
        return data, r.headers.get("Content-Type", "")


def _pexels(q, orient):
    key = os.environ.get("PEXELS_API_KEY", "").strip()
    if not key:
        return []
    u = "https://api.pexels.com/v1/search?" + urllib.parse.urlencode({"query": q, "per_page": 15, "orientation": orient})
    js = json.loads(_get(u, {"Authorization": key})[0])
    return [{"url": p["src"].get("large2x") or p["src"]["large"], "credit": f"Foto: {p.get('photographer', '')} / Pexels"}
            for p in js.get("photos", []) if _cocok(q, (p.get("alt") or "") + " " + (p.get("url") or "").replace("-", " "))]


def _pixabay(q, orient):
    key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not key:
        return []
    o = {"portrait": "vertical", "landscape": "horizontal"}.get(orient, "all")
    u = "https://pixabay.com/api/?" + urllib.parse.urlencode(
        {"key": key, "q": q[:100], "image_type": "photo", "orientation": o, "per_page": 20, "safesearch": "true", "min_width": 900})
    js = json.loads(_get(u)[0])
    return [{"url": h["largeImageURL"], "credit": f"Foto: {h.get('user', '')} / Pixabay"} for h in js.get("hits", []) if h.get("largeImageURL") and _cocok(q, h.get("tags", ""))]


def _openverse(q, orient):
    asp = {"portrait": "tall", "landscape": "wide", "square": "square"}[orient]
    out = []
    for lic in ("cc0,pdm", "by,by-sa"):
        u = "https://api.openverse.org/v1/images/?" + urllib.parse.urlencode(
            {"q": q, "license": lic, "page_size": 30, "mature": "false", "aspect_ratio": asp, "size": "large,medium",
             "category": "photograph", "excluded_source": "flickr,wikimedia"})
        try:
            js = json.loads(_get(u)[0])
        except Exception:
            continue
        for p in js.get("results", []):
            if (p.get("width") or 0) < 700 or not p.get("url"):
                continue
            teks = (p.get("title") or "") + " " + " ".join(t.get("name", "") for t in (p.get("tags") or []) if isinstance(t, dict))
            if not _cocok(q, teks):
                continue
            lc = (p.get("license") or "").upper()
            who = (p.get("creator") or "").strip()[:28]
            cr = f"Foto: {who} ({'CC ' + lc if lc not in ('CC0', 'PDM') else lc})" if who else f"Foto: Openverse ({lc})"
            out.append({"url": p["url"], "credit": cr})
        if len(out) >= 4:
            break
    return out


def _cari(q, orient, pakai):
    for sumber in (_pexels, _pixabay, _openverse):
        try:
            kandidat = [k for k in sumber(q, orient) if k["url"] not in pakai]
        except Exception as e:  # noqa: BLE001
            print("foto:", sumber.__name__, q, e)
            continue
        top = kandidat[:6]
        random.shuffle(top)
        for k in top:
            try:
                data, ct = _get(k["url"])
                if ct.startswith("image/") and len(data) > 15_000:
                    return k, data, ct.split(";")[0]
            except Exception:
                continue
    return None, None, None


# slide yang foto-nya lebar (pita) vs tegak/kotak, per variasi
ORIENT = [["portrait", "square", "portrait"], ["landscape", "square"], ["portrait", "landscape", "square"], ["square", "landscape"], ["square", "landscape"]]


def foto_deck(deck):
    """Isi deck['foto_src'] = [{q,url,credit}] dan kembalikan [(dataurl, credit)]."""
    qs = list(deck.get("foto") or [])
    pil = deck.get("pilar") if deck.get("pilar") in CADANGAN else "desa"
    lama = deck.get("foto_src") or []
    src, hasil, pakai = [], [], set()
    for i in range(5):
        q = " ".join(w for w in str(qs[i] if i < len(qs) and qs[i] else "").split() if w.lower() not in TABU and w.lower() not in ("government", "official", "meeting"))
        q = q.strip() or CADANGAN[pil][i]
        old = lama[i] if i < len(lama) and isinstance(lama[i], dict) else {}
        k = data = ct = None
        if old.get("q") == q and old.get("url"):
            try:
                data, ct = _get(old["url"])
                k = old
            except Exception:
                k = None
        if not k:
            orient = ORIENT[i][deck["gaya"][i] % len(ORIENT[i])]
            k, data, ct = _cari(q, orient, pakai)
            if not k and q != CADANGAN[pil][i]:
                k, data, ct = _cari(CADANGAN[pil][i], orient, pakai)
        if k:
            pakai.add(k["url"])
            src.append({"q": q, "url": k["url"], "credit": k.get("credit", "")})
            hasil.append((f"data:{ct or 'image/jpeg'};base64," + base64.b64encode(data).decode(), k.get("credit", "")))
        else:
            src.append({"q": q})
            hasil.append((None, ""))
    deck["foto_src"] = src
    return hasil


def _b64file(p):
    p = ROOT / "renderer" / p
    return "data:image/png;base64," + base64.b64encode(p.read_bytes()).decode() if p.exists() else None


def render(deck, out_dir, photo_bytes=None):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    g = deck.get("gaya")
    if not (isinstance(g, list) and len(g) == 5):
        deck["gaya"] = [random.randrange(n) for n in NVAR]
    fotos = foto_deck(deck) if os.environ.get("FOTO", "1") != "0" else [(None, "")] * 5
    html = TPL.read_text(encoding="utf-8")
    js = lambda o: json.dumps(o, ensure_ascii=False).replace("<", "\\u003c")  # noqa: E731
    rep = {
        "window.DECK=/*DECK*/null": "window.DECK=" + js(deck),
        "window.PHOTOS=/*PHOTOS*/null": "window.PHOTOS=" + js([f[0] for f in fotos]),
        "window.CREDITS=/*CREDITS*/null": "window.CREDITS=" + js([f[1] for f in fotos]),
        "window.LOGO=/*LOGO*/null": "window.LOGO=" + js(_b64file("logo.png")),
        "window.LOGOW=/*LOGOW*/null": "window.LOGOW=" + js(_b64file("logo-white.png")),
    }
    if photo_bytes:
        rep["window.PHOTO=/*PHOTO*/null"] = 'window.PHOTO="data:image/jpeg;base64,' + base64.b64encode(photo_bytes).decode() + '"'
    for a, b in rep.items():
        html = html.replace(a, b, 1)
    # file sementara di folder renderer supaya font lokal ikut termuat
    fd, tmp = tempfile.mkstemp(suffix=".html", dir=TPL.parent)
    os.close(fd)
    Path(tmp).write_text(html, encoding="utf-8")
    try:
        res = subprocess.run(
            [chrome(), "--headless=new", "--disable-gpu", "--no-sandbox", "--allow-file-access-from-files",
             "--virtual-time-budget=20000", "--run-all-compositor-stages-before-draw", "--dump-dom", "file://" + tmp],
            capture_output=True, text=True, timeout=180)
    finally:
        os.remove(tmp)
    dom = res.stdout
    a = dom.find('<pre id="o">')
    b = dom.find("</pre>", a)
    pre = dom[a + 12:b] if a >= 0 and b > a else ""
    if not pre.startswith("BEGIN"):
        raise RuntimeError("Render gagal: " + (res.stderr or "")[-400:])
    body = [l for l in pre.splitlines() if l.startswith("data:image")]
    files = []
    for i, line in enumerate(body[:5]):
        data = line.strip().split(",", 1)[1]
        p = out_dir / f"slide-{i + 1}.jpg"
        p.write_bytes(base64.b64decode(data))
        files.append(p)
    if len(files) != 5:
        raise RuntimeError("Jumlah slide tidak 5")
    return files


if __name__ == "__main__":
    import sys
    d = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    print(render(d, sys.argv[2]))
