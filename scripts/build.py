#!/usr/bin/env python3
"""tr-iptv build script: generates playlist.m3u, epg.xml and STATUS.md.
All EPG from tvyayinakisi.com via epg_slug field in channels.json."""

import json, os, re, sys, html as _html
from datetime import datetime, timezone, timedelta
from xml.sax.saxutils import escape as xml_escape

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHANNELS_FILE = os.path.join(BASE_DIR, "channels.json")
M3U_FILE = os.path.join(BASE_DIR, "playlist.m3u")
EPG_FILE = os.path.join(BASE_DIR, "epg.xml")
STATUS_FILE = os.path.join(BASE_DIR, "STATUS.md")
EPG_URL = "https://raw.githubusercontent.com/admineren/tr-iptv/main/epg.xml"

TZ_OFFSET = "+0300"
TURKEY_TZ = timezone(timedelta(hours=3))


def load_channels():
    with open(CHANNELS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)["channels"]


def parse_epg_date(epg_path):
    if not os.path.isfile(epg_path):
        return None
    with open(epg_path, "r", encoding="utf-8") as f:
        content = f.read()
    m = re.search(r'<programme start="(\d{4})(\d{2})(\d{2})', content)
    if not m:
        return None
    return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=TURKEY_TZ).date()


def count_epg_programmes(epg_path):
    if not os.path.isfile(epg_path):
        return 0
    with open(epg_path, "r", encoding="utf-8") as f:
        return f.read().count("<programme ")


def epg_cache_valid(force_epg=False):
    if force_epg:
        print("[epg] --force-epg: onbellek gecersiz sayiliyor")
        return False
    prog_count = count_epg_programmes(EPG_FILE)
    if prog_count < 100:
        print(f"[epg] Onbellekteki EPG'de {prog_count} program var (<100), yeniden cekilecek")
        return False
    epg_date = parse_epg_date(EPG_FILE)
    today = datetime.now(TURKEY_TZ).date()
    if epg_date is None:
        print("[epg] Onbellekteki EPG tarihi okunamadi, yeniden cekilecek")
        return False
    if epg_date == today:
        print(f"[epg] Onbellek guncel ({today}), EPG yeniden cekilmiyor ({prog_count} program)")
        return True
    print(f"[epg] Onbellekteki EPG {epg_date} tarihli (bugun: {today}), yeniden cekiliyor")
    return False


def fetch_url(url, timeout=30):
    import urllib.request, ssl
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return resp.read().decode("utf-8", errors="replace")


def resolve_youtube_live(youtube_url):
    """yt-dlp ile YouTube canli yayinindan en yuksek kaliteli HLS URL'sini cikarir.
    Rate-limit/gecici hatalara karsi 2 kez dener, alternatif formatlari da arar."""
    import subprocess, json, time
    for attempt in range(2):
        try:
            result = subprocess.run(
                ['yt-dlp', '-j', '--no-playlist', '--no-warnings',
                 '--extractor-retries', '3', youtube_url],
                capture_output=True, text=True, timeout=45
            )
            if result.returncode == 0:
                data = json.loads(result.stdout)
                best_hls = None
                best_height = 0
                for fmt in data.get('formats', []):
                    url = fmt.get('url', '')
                    h = fmt.get('height', 0) or 0
                    # HLS (m3u8) veya direkt HTTP stream URL'lerini dene
                    if ('m3u8' in url or 'googlevideo.com' in url) and h >= best_height and h <= 2160:
                        best_hls = url
                        best_height = h
                if best_hls:
                    return best_hls, best_height
                # Son care: format yoksa 'url' alanini dene
                direct_url = data.get('url', '')
                if direct_url and 'googlevideo.com' in direct_url:
                    return direct_url, 720
                return None, "HLS format bulunamadi"
            if attempt == 0:
                time.sleep(2)  # Rate-limit asimi icin bekle
                continue
            return None, f"yt-dlp: {result.stderr[:200]}"
        except FileNotFoundError:
            return None, "yt-dlp kurulu degil"
        except json.JSONDecodeError:
            if attempt == 0:
                time.sleep(2)
                continue
            return None, "yt-dlp JSON parse hatasi"
        except subprocess.TimeoutExpired:
            if attempt == 0:
                time.sleep(2)
                continue
            return None, "yt-dlp zaman asimi"
        except Exception as e:
            if attempt == 0:
                time.sleep(2)
                continue
            return None, str(e)
def get_stream_info(subdomain, stream_url_override=None, stream_url_fallback=None):
    import urllib.request, ssl
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    # YouTube canli yayin URL'si ise yt-dlp ile coz
    if stream_url_override and ('youtube.com/watch' in stream_url_override or 'youtu.be' in stream_url_override):
        hls_url, height_or_err = resolve_youtube_live(stream_url_override)
        if hls_url:
            return (f"{height_or_err}p", True, None), hls_url
        return (f"HATA", False, f"YouTube: {height_or_err}"), stream_url_override

    def _try_url(url, timeout=15):
        # Stream URL'ye gore dinamik Referer belirle
        ref = "https://www.atv.com.tr/"
        if "tele1" in url: ref = "https://tele1.com.tr/"
        elif "ensonhaber" in url: ref = "https://www.ensonhaber.com/"
        elif "halktv" in url: ref = "https://halktv.com.tr/"
        elif "bikanal" in url: ref = "https://www.bikanal.com/"
        elif "beyaztv" in url: ref = "https://www.beyaztv.com.tr/"
        elif "dogus.daioncdn" in url: ref = "https://www.ntv.com.tr/"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": ref})
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return resp.read().decode("utf-8", errors="replace")

    def _parse_body(body, url):
        if body.count("#EXTINF:") > 3:
            bw = re.findall(r"BANDWIDTH=(\d+)", body)
            ress = re.findall(r"RESOLUTION=(\d+)x(\d+)", body)
            if ress:
                max_h = max(int(h) for w, h in ress)
                info = (f"{max_h}p", True, None) if max_h >= 1080 else (f"{max_h}p", False, None)
                if max_h == 0:
                    info = ("720p", False, None)
                return info, url
            if bw:
                max_bw = max(int(b) for b in bw)
                return (("1080p", True, None) if max_bw >= 5000000 else ("720p", False, None)), url
            return ("1080p", True, None), url
        ress = re.findall(r"RESOLUTION=(\d+)x(\d+)", body)
        if not ress:
            return ("720p", False, None), url
        max_h = max(int(h) for w, h in ress)
        has_1080 = any(int(h) >= 1080 for w, h in ress)
        if max_h >= 2160: res_info = ("2160p", has_1080, None)
        elif max_h >= 1080: res_info = ("1080p", has_1080, None)
        elif max_h >= 720: res_info = ("720p", False, None)
        else: res_info = (f"{max_h}p", False, None)
        return res_info, url

    urls_to_try = []
    primary_url = stream_url_override or f"https://{subdomain}.medya.trt.com.tr/master.m3u8"
    urls_to_try.append(primary_url)
    if stream_url_fallback:
        urls_to_try.append(stream_url_fallback)

    last_error = None
    for url in urls_to_try:
        try:
            body = _try_url(url, timeout=15)
            return _parse_body(body, url)
        except Exception as e:
            last_error = e
            # Ilk denemede hata aldiysak 1 kez daha dene (intermittent timeout'lara karsi)
            try:
                import time
                time.sleep(1)
                body = _try_url(url, timeout=20)
                return _parse_body(body, url)
            except Exception:
                continue  # siradaki URL'ye gec

    reason = str(last_error)
    if "404" in reason: reason = "HTTP 404"
    elif "403" in reason: reason = "HTTP 403"
    elif "timeout" in reason.lower(): reason = "Zaman asimi"
    elif "Name or service" in reason or "getaddrinfo" in reason: reason = "DNS cozulemedi"
    return (("HATA", False, reason), primary_url)


def load_existing_playlist_urls():
    """Mevcut playlist.m3u'daki kanal -> stream URL eslemesini dondurur."""
    urls = {}
    if not os.path.isfile(M3U_FILE):
        return urls
    with open(M3U_FILE, "r", encoding="utf-8") as f:
        lines = f.readlines()
    current_id = None
    for line in lines:
        m = re.search(r'tvg-id="([^"]+)"', line)
        if m:
            current_id = m.group(1)
        elif current_id and line.strip() and not line.startswith("#") and not line.startswith("#EXTM3U"):
            urls[current_id] = line.strip()
            current_id = None
    return urls


def build_m3u(channels, write=True):
    """channels listesindeki kanallari test edip stream bilgilerini dondurur.
    write=True ise playlist.m3u'yu bastan yazar, False ise sadece bilgi dondurur."""
    # YouTube kanallari icin eski HLS U**'lerini yukle (yt-dlp basarisiz olursa kullanilacak)
    old_urls = load_existing_playlist_urls()

    lines = [f'#EXTM3U x-tvg-url="{EPG_URL}"']
    channel_streams = {}
    for ch in channels:
        slug = ch["slug"]
        sub = ch.get("subdomain", "")
        tvg_id = ch["id"]
        logo = ch["tvg_logo"]
        group = ch["group"]
        name = ch["name"]
        stream_url_override = ch.get("stream_url")
        stream_url_720_override = ch.get("stream_url_720")
        (max_res, has_higher, error_msg), master_url = get_stream_info(sub, stream_url_override, stream_url_720_override)

        # YouTube kanallari: HLS cozulmusse kullan, cozulemezse eski HLS U**'sini koru
        is_youtube = stream_url_override and ('youtube.com/watch' in stream_url_override or 'youtu.be' in stream_url_override)
        if is_youtube:
            if error_msg:
                # HLS cozulemedi -> eski HLS U**'sini dene (varsa)
                old_url = old_urls.get(tvg_id, "")
                if old_url and 'googlevideo.com' in old_url:
                    master_url = old_url
                    print(f"  [m3u] {name}: yt-dlp basarisiz, eski HLS U** korundu")
                    error_msg = None
                else:
                    # Hic HLS yoksa orijinal YouTube URL'sini kullan (VLC'de acilir)
                    master_url = stream_url_override
                    max_res = "720p"
                    error_msg = None
                    print(f"  [m3u] {name}: HLS cozulemedi, YouTube URL eklendi ({stream_url_override})")
            else:
                print(f"  [m3u] {name}: HLS cozuldu ({max_res})")

        master_720_url = stream_url_720_override or (f"https://{sub}.medya.trt.com.tr/master_720.m3u8" if not stream_url_override else "")
        is_ok = error_msg is None

        # Kanali her zaman ekle (YouTube dahil)
        res_label = f" ({max_res})"
        lines.append(f'#EXTINF:-1 tvg-id="{tvg_id}" tvg-logo="{logo}" group-title="{group}",{name}{res_label}')
        lines.append(master_url)
        if has_higher and master_720_url and not is_youtube:
            lines.append(f'#EXTINF:-1 tvg-id="{tvg_id}" tvg-logo="{logo}" group-title="{group}",{name} (720p)')
            lines.append(master_720_url)

        if not is_ok:
            print(f"  [m3u] {name}: {error_msg}")

        channel_streams[slug] = {
            "master": master_url, "master_720": master_720_url if has_higher and not is_youtube else None,
            "res": max_res, "ok": is_ok, "error": error_msg,
        }
    if write:
        content = "\n".join(lines) + "\n"
        with open(M3U_FILE, "w", encoding="utf-8") as f:
            f.write(content)
        print(f"[m3u] {M3U_FILE} yazildi ({len(channels)} kanal)")
    return channel_streams


# ===================== EPG — TEK FONKSIYON =====================

def extract_tvyayinakisi_schedule(html):
    """Genel tvyayinakisi.com EPG ayrıştırıcısı — tüm kanallar aynı HTML yapısını kullanır."""
    text = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.DOTALL)
    progs = []
    pattern = re.compile(
        r'<div\s+class="time"[^>]*>.*?<time><strong>(\d{2})</strong>:(\d{2})</time>.*?</div>'
        r'.*?<div\s+class="title">\s*(.*?)\s*</div>', re.DOTALL)
    for m in pattern.finditer(text):
        hh, mm, title = m.group(1), m.group(2), m.group(3).strip()
        # Kategori span'ini (program-type-badge) içindeki metinle birlikte kaldır
        title = re.sub(r'<span[^>]*>.*?</span>', '', title, flags=re.DOTALL)
        title = re.sub(r'<[^>]+>', '', title).strip()
        title = re.sub(r'\s{2,}', ' ', title).strip()
        title = _html.unescape(title)
        if title:
            progs.append((f"{hh}:{mm}", title))
    if not progs:
        pattern2 = re.compile(
            r'<time><strong>(\d{2})</strong>:(\d{2})</time>.*?<div\s+class="title">\s*(.*?)\s*<span', re.DOTALL)
        for m in pattern2.finditer(text):
            hh, mm, title = m.group(1), m.group(2), m.group(3).strip()
            title = re.sub(r'<span[^>]*>.*?</span>', '', title, flags=re.DOTALL)
            title = re.sub(r'<[^>]+>', '', title).strip()
            if title:
                progs.append((f"{hh}:{mm}", title))
    return progs


def fetch_epg(channels):
    """Tek EPG fonksiyonu: epg_slug alanı olan tüm kanalların EPG'sini
    tvyayinakisi.com adresinden çeker. Slug'ı olmayan kanallar atlanır."""
    schedules = {}
    for ch in channels:
        epg_slug = ch.get("epg_slug")
        if not epg_slug:
            continue
        url = f"https://www.tvyayinakisi.com/{epg_slug}-yayin-akisi/"
        try:
            print(f"  [epg] {epg_slug} -> {url}")
            html = fetch_url(url, timeout=15)
            print(f"    HTML {len(html)} karakter")
            progs = extract_tvyayinakisi_schedule(html)
            if progs:
                schedules[epg_slug] = progs
                print(f"    {epg_slug}: {len(progs)} program")
                for t, p in progs[:3]:
                    print(f"      {t} -> {p}")
            else:
                print(f"    {epg_slug}: program bulunamadi")
        except Exception as e:
            print(f"    {epg_slug}: HATA - {e}")
    return schedules


def build_epg(channels, schedules, today=None):
    """Program listesini XMLTV formatina (Türkiye saati +0300) donusturur."""
    slug_to_id = {ch.get("epg_slug", ch["slug"]): ch["id"] for ch in channels}
    now_turkey = datetime.now(TURKEY_TZ)
    if today is None:
        today = now_turkey.date()

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<!DOCTYPE tv SYSTEM "https://raw.githubusercontent.com/iptv-org/epg/master/spec/xmltv.dtd">',
        f'<tv generator-info-name="tr-iptv build.py" generator-info-url="https://github.com/admineren/tr-iptv">',
    ]

    seen_ch_ids = set()
    for ch in channels:
        cid = ch["id"]
        if cid in seen_ch_ids:
            continue
        seen_ch_ids.add(cid)
        logo = xml_escape(ch["tvg_logo"])
        name = xml_escape(ch["name"])
        lines.append(f'  <channel id="{cid}">')
        lines.append(f'    <display-name>{name}</display-name>')
        if logo:
            lines.append(f'    <icon src="{logo}"/>')
        lines.append(f'  </channel>')

    prog_count = 0
    seen_progs = set()

    for slug, prog_list in sorted(schedules.items()):
        tvg_id = slug_to_id.get(slug)
        if not tvg_id:
            print(f"  [epg] UYARI: {slug} icin tvg_id bulunamadi, atlaniyor")
            continue
        if not prog_list:
            continue

        prog_list.sort(key=lambda x: x[0])
        entries = []
        current_date = today

        for i, (time_str, title) in enumerate(prog_list):
            if ":" not in time_str:
                continue
            h, m = map(int, time_str.split(":"))
            if i > 0:
                prev_h = int(prog_list[i-1][0].split(":")[0])
                if h < 7 and prev_h >= 20:
                    current_date += timedelta(days=1)
            dt = datetime(current_date.year, current_date.month, current_date.day,
                         h, m, 0, tzinfo=TURKEY_TZ)
            entries.append((dt, title))

        for i in range(len(entries)):
            start_dt, title = entries[i]
            end_dt = entries[i + 1][0] if i + 1 < len(entries) else start_dt + timedelta(minutes=30)
            if end_dt <= start_dt:
                end_dt = start_dt + timedelta(minutes=30)

            st_str = start_dt.strftime("%Y%m%d%H%M%S") + " " + TZ_OFFSET
            et_str = end_dt.strftime("%Y%m%d%H%M%S") + " " + TZ_OFFSET

            dedup_key = f"{tvg_id}|{st_str}|{title}"
            if dedup_key in seen_progs:
                continue
            seen_progs.add(dedup_key)

            lines.append(f'  <programme start="{st_str}" stop="{et_str}" channel="{tvg_id}">')
            lines.append(f'    <title>{xml_escape(title)}</title>')
            lines.append(f'  </programme>')
            prog_count += 1

    lines.append('</tv>')
    with open(EPG_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"[epg] {EPG_FILE} yazildi ({prog_count} program)")
    return prog_count, today


def build_status(channels, channel_streams, schedules, prog_count, epg_fresh, build_time):
    now_turkey = datetime.now(TURKEY_TZ)
    total = len(channels)

    epg_ch_ids = set()
    for ch in channels:
        cid = ch["id"]
        es = ch.get("epg_slug", "")
        if es and es in schedules:
            epg_ch_ids.add(cid)
    if not schedules and os.path.isfile(EPG_FILE):
        with open(EPG_FILE, "r") as f:
            content = f.read()
        epg_ch_ids = set(re.findall(r'channel id="([^"]+)"', content))

    ch_lines = []
    streams_ok = 0
    streams_fail = []
    for ch in channels:
        slug = ch["slug"]
        name = ch["name"]
        sub = ch.get("subdomain", "")
        stream_info = channel_streams.get(slug, {})
        res = stream_info.get("res", "?")
        ok = stream_info.get("ok", True)
        err = stream_info.get("error")
        has_epg = ch["id"] in epg_ch_ids
        epg_str = "✅ EPG" if has_epg else "❌ EPG yok"
        status_icon = "✅" if ok else "❌"
        ch_lines.append(f"| {name} | `{sub}` | {res} | {status_icon} | {epg_str} |")
        if ok:
            streams_ok += 1
        else:
            streams_fail.append((name, err or "Bilinmeyen hata"))

    epg_channels = len(epg_ch_ids)
    epg_percent = round(epg_channels / total * 100) if total else 0

    if streams_fail:
        error_header = "⚠️ **Hata Veren Kanallar**\n\n"
        for ch_name, ch_err in streams_fail:
            error_header += f"- **{ch_name}**: `{ch_err}`\n"
        error_header += "\n---\n\n"
    else:
        error_header = "✅ **Tüm kanallar aktif**\n\n---\n\n"

    status = f"""# tr-iptv — Durum Raporu

**Son güncelleme:** {build_time.strftime('%d %B %Y %H:%M')} (+0300)

{error_header}## Özet

| Metrik | Değer |
|---|---|
| Toplam kanal | {total} |
| Çalışan stream | {streams_ok}/{total} |
| EPG'li kanal | {epg_channels}/{total} (%{epg_percent}) |
| Toplam program | {prog_count} |
| EPG tarihi | {now_turkey.date()} ({"güncel ✅" if epg_fresh else "yeniden çekildi"}) |

## Kanallar

| Kanal | Subdomain/Stream | Çözünürlük | Stream | EPG |
|---|---|---|---|---|
"""
    status += "\n".join(ch_lines) + "\n"
    status += f"""
## EPG Bilgisi

- **EPG dosyası:** `epg.xml` ({prog_count} program, {epg_channels} kanal)
- **Zaman dilimi:** UTC+3 (Türkiye)

---
*Otomatik oluşturulmuştur — {build_time.strftime('%Y-%m-%d %H:%M')}*
"""
    with open(STATUS_FILE, "w", encoding="utf-8") as f:
        f.write(status)
    print(f"[status] {STATUS_FILE} yazildi ({total} kanal, {prog_count} program)")


def load_existing_playlist():
    """Mevcut playlist.m3u'daki kanal slug'larini dondurur (--quick modu icin)."""
    if not os.path.isfile(M3U_FILE):
        return set()
    existing = set()
    with open(M3U_FILE, "r", encoding="utf-8") as f:
        for line in f:
            m = re.search(r'tvg-id="([^"]+)"', line)
            if m:
                existing.add(m.group(1))
    return existing


def main():
    import argparse
    parser = argparse.ArgumentParser(description="tr-iptv build script")
    parser.add_argument("--force-epg", action="store_true",
                        help="EPG onbelleğini zorla gecersiz kil ve yeniden cek")
    parser.add_argument("--quick", action="store_true",
                        help="Sadece yeni kanallari kontrol et, mevcut kanallari yeniden test etme")
    args = parser.parse_args()

    build_time = datetime.now(TURKEY_TZ)
    print("[build] tr-iptv build basliyor...")
    channels = load_channels()
    print(f"[build] {len(channels)} kanal yuklendi")

    if args.quick:
        existing_ids = load_existing_playlist()
        new_channels = [ch for ch in channels if ch["id"] not in existing_ids]
        old_channels = [ch for ch in channels if ch["id"] in existing_ids]
        print(f"[build] Hizli mod: {len(old_channels)} mevcut + {len(new_channels)} yeni kanal")

        # Yeni kanallari test et (dosyaya yazmadan)
        new_streams = build_m3u(new_channels, write=False) if new_channels else {}

        # Mevcut playlist'ten eski kanal bilgilerini oku
        old_streams = {}
        if os.path.isfile(M3U_FILE):
            with open(M3U_FILE, "r", encoding="utf-8") as f:
                old_content = f.read()
            for ch in old_channels:
                sid = ch["id"]
                slug = ch["slug"]
                # Stream durumunu STATUS.md'den bul
                old_streams[slug] = {"master": "", "master_720": None, "res": "?", "ok": True, "error": None}

        # playlist.m3u'yu guncelle: eski icerik + yeni kanallar
        if os.path.isfile(M3U_FILE):
            with open(M3U_FILE, "r", encoding="utf-8") as f:
                existing_lines = f.read()
            # Basliktaki #EXTM3U satirini koru, yeni kanal ekstradan ekle
            new_lines = []
            if new_channels:
                for ch in new_channels:
                    slug = ch["slug"]
                    si = new_streams.get(slug, {})
                    master = si.get("master", ch.get("stream_url", ""))
                    res = si.get("res", "?")
                    tvg_id = ch["id"]
                    logo = ch["tvg_logo"]
                    group = ch["group"]
                    name = ch["name"]
                    res_label = f" ({res})"
                    new_lines.append(f'#EXTINF:-1 tvg-id="{tvg_id}" tvg-logo="{logo}" group-title="{group}",{name}{res_label}')
                    new_lines.append(master)
                    master_720 = si.get("master_720")
                    if master_720:
                        new_lines.append(f'#EXTINF:-1 tvg-id="{tvg_id}" tvg-logo="{logo}" group-title="{group}",{name} (720p)')
                        new_lines.append(master_720)
            if new_lines:
                # Insert before the last newline
                if existing_lines.endswith("\n"):
                    existing_lines = existing_lines.rstrip("\n") + "\n" + "\n".join(new_lines) + "\n"
                else:
                    existing_lines += "\n" + "\n".join(new_lines) + "\n"
                with open(M3U_FILE, "w", encoding="utf-8") as f:
                    f.write(existing_lines)
                print(f"[m3u] {M3U_FILE} yeni {len(new_channels)} kanal eklendi")
        else:
            # Ilk defa calisiyor
            build_m3u(channels)

        channel_streams = {**old_streams, **new_streams}

        # EPG'yi yeniden cekme, mevcut kullan
        prog_count = count_epg_programmes(EPG_FILE) if os.path.isfile(EPG_FILE) else 0
        epg_fresh = True
        schedules = {}

        # STATUS.md'yi guncelle
        build_status(channels, channel_streams, schedules, prog_count, epg_fresh, build_time)

    else:
        # Normal mod - tum kanallari yenile
        channel_streams = build_m3u(channels)

        prog_count = 0
        schedules = {}
        epg_fresh = False

        if epg_cache_valid(force_epg=args.force_epg):
            epg_fresh = True
            prog_count = count_epg_programmes(EPG_FILE)
        else:
            print("[epg] tvyayinakisi.com...")
            schedules = fetch_epg(channels)

            if schedules:
                prog_count, _ = build_epg(channels, schedules)
            else:
                print("[epg] EPG verisi alinamadi")
                if os.path.isfile(EPG_FILE):
                    prog_count = count_epg_programmes(EPG_FILE)
                    print(f"[epg] Mevcut EPG korunuyor ({prog_count} program)")

        build_status(channels, channel_streams, schedules, prog_count, epg_fresh, build_time)

    # Ozet bilgisi (hem normal hem quick icin)
    epg_ch_ids_built = set()
    for ch in channels:
        cid = ch["id"]
        es = ch.get("epg_slug", "")
        if es:
            epg_ch_ids_built.add(cid)
    # EPG'de gercekten olanlari kontrol et
    if os.path.isfile(EPG_FILE):
        with open(EPG_FILE, "r") as f:
            content = f.read()
        epg_ch_ids_in_file = set(re.findall(r'channel id="([^"]+)"', content))
        channels_with_epg = len(epg_ch_ids_in_file)
        missing = [ch["name"] for ch in channels if ch["id"] not in epg_ch_ids_in_file]
    else:
        channels_with_epg = 0
        missing = [ch["name"] for ch in channels]

    print(f"\n[build] OZET: {len(channels)} kanal, {prog_count} EPG programi, {channels_with_epg} kanal EPG'li")
    if missing:
        print(f"[build] UYARI: EPG'siz kanallar: {', '.join(missing)}")


if __name__ == "__main__":
    main()