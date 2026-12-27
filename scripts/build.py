#!/usr/bin/env python3
"""tr-iptv build script: generates playlist.m3u and epg.xml from channels.json + TRT yayin-akisi HTML."""

import json, os, re, sys
from datetime import datetime, timezone, timedelta
from xml.sax.saxutils import escape as xml_escape

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHANNELS_FILE = os.path.join(BASE_DIR, "channels.json")
M3U_FILE = os.path.join(BASE_DIR, "playlist.m3u")
EPG_FILE = os.path.join(BASE_DIR, "epg.xml")
EPG_URL = "https://raw.githubusercontent.com/admineren/tr-iptv/main/epg.xml"

TRT_EPG_URL = "https://www.trt.net.tr/yayin-akisi"

TZ_OFFSET = "+0300"
TURKEY_TZ = timezone(timedelta(hours=3))

# Name mapping: HTML'de gorunen kanal adi -> channels.json slug
# HTML'deki adlar genelde BUYUK harf, channels.json'da karisik
NAME_TO_SLUG_OVERRIDE = {
    "TRT 1": "trt1",
    "TRT 2": "trt2",
    "TRT BELGESEL": "trtbelgesel",
    "TRT HABER": "trthaber",
    "TRT SPOR": "trtspor1",
    "TRT SPOR YILDIZ": "trtspor2",
    "TRT MÜZİK": "trtmuzik",
    "TRT ÇOCUK": "trtcocuk",
    "TRT DİYANET ÇOCUK": "trtdiyanetcocuk",
    "TRT TÜRK": "trtturk",
    "TRT AVAZ": "trtavaz",
    "TRT KURDÎ": "trtkurdi",
    "TRT WORLD": "trtworld",
    "TRT Genç": "trtgenc",
    "TRT ARABİ": "trtarabi",
    "TRT ARABI": "trtarabi",
    "TRT Arabiya": "trtarabi",
    "TRT EBA": "trteba-ortaokul",
}


def load_channels():
    with open(CHANNELS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)["channels"]


def get_stream_resolution(subdomain):
    """master.m3u8'den en yuksek cozunurlugu ve 720p var mi diye doner."""
    import urllib.request, ssl
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    url = f"https://{subdomain}.medya.trt.com.tr/master.m3u8"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10, context=ctx) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            ress = re.findall(r"RESOLUTION=(\d+)x(\d+)", body)
            if not ress:
                return "720p", False
            max_h = max(int(h) for w, h in ress)
            has_1080 = any(int(h) >= 1080 for w, h in ress)
            if max_h >= 2160:
                return "2160p", has_1080
            elif max_h >= 1440:
                return "1440p", has_1080
            elif max_h >= 1080:
                return "1080p", has_1080
            elif max_h >= 720:
                return "720p", False
            else:
                return f"{max_h}p", False
    except Exception:
        return "720p", False


def build_m3u(channels):
    lines = [
        f'#EXTM3U x-tvg-url="{EPG_URL}"',
    ]
    for ch in channels:
        slug = ch["slug"]
        sub = ch["subdomain"]
        tvg_id = ch["id"]
        logo = ch["tvg_logo"]
        group = ch["group"]
        name = ch["name"]

        max_res, has_higher = get_stream_resolution(sub)
        res_label = f" ({max_res})"

        master_url = f"https://{sub}.medya.trt.com.tr/master.m3u8"
        master_720_url = f"https://{sub}.medya.trt.com.tr/master_720.m3u8"

        lines.append(f'#EXTINF:-1 tvg-id="{tvg_id}" tvg-logo="{logo}" group-title="{group}",{name}{res_label}')
        lines.append(master_url)

        if has_higher:
            lines.append(f'#EXTINF:-1 tvg-id="{tvg_id}" tvg-logo="{logo}" group-title="{group}",{name} (720p)')
            lines.append(master_720_url)

    content = "\n".join(lines) + "\n"
    with open(M3U_FILE, "w", encoding="utf-8") as f:
        f.write(content)
    channel_count = len(channels)
    print(f"[m3u] {M3U_FILE} yazildi ({channel_count} kanal)")


def fetch_html():
    """Fetch TRT yayin akisi sayfasini."""
    import urllib.request, ssl
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    print(f"[epg] {TRT_EPG_URL} fetch ediliyor...")
    req = urllib.request.Request(TRT_EPG_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
        html = resp.read().decode("utf-8", errors="replace")
    print(f"[epg] HTML {len(html)} karakter")
    return html


def extract_schedules(html):
    """Regex ile HTML'den kanal programlarini cikarir.
    
    HTML yapisi:
      <h2 class="card-texts">\n      KANAL ADI Yayın Akışı\n    </h2>
      ...
      <span class="livestream-time">\n              HH.MM\n            </span>
      <span class="livestream-title">\n              PROGRAM ADI\n            </span>
    """
    schedules = {}  # slug -> [(time_str, title), ...]
    
    # Her kanal blogunu bul
    # Kanal adi ile baslayip bir sonraki kanal adina veya HTML sonuna kadar al
    channel_pattern = re.compile(
        r'<h2 class="card-texts">\s*(.+?)\s+Yayın Akışı\s*</h2>'
        r'(.*?)(?=<h2 class="card-texts">|\Z)',
        re.DOTALL
    )
    
    found_count = 0
    seen_slugs = set()
    for m in channel_pattern.finditer(html):
        name_raw = m.group(1).strip()
        content = m.group(2)
        
        # Slug bul
        slug = NAME_TO_SLUG_OVERRIDE.get(name_raw)
        if not slug:
            # Case-insensitive ara
            for key, val in NAME_TO_SLUG_OVERRIDE.items():
                if key.lower() == name_raw.lower():
                    slug = val
                    break
        if not slug:
            print(f"  [epg] UYARI: '{name_raw}' kanali taninmadi, atlaniyor")
            continue
        
        # Programlari cikar
        prog_pattern = re.compile(
            r'livestream-time">\s*(\d+)[\.:](\d+)\s*</span>\s*'
            r'<span class="livestream-title">\s*(.*?)\s*</span>',
            re.DOTALL
        )
        
        progs = []
        for pm in prog_pattern.finditer(content):
            hh, mm, title = pm.group(1), pm.group(2), pm.group(3)
            # HTML entities temizle
            title = title.replace("&quot;", "\"").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
            progs.append((f"{hh}:{mm}", title.strip()))
        
        if progs:
            if slug in seen_slugs:
                continue  # HTML'de ayni kanal tekrar ediyor
            seen_slugs.add(slug)
            schedules[slug] = progs
            found_count += 1
            print(f"  [epg] {name_raw} ({slug}): {len(progs)} program")
    
    print(f"[epg] Toplam {found_count} kanal icin program bulundu")
    return schedules


def build_epg(channels, schedules):
    """Program listesini XMLTV formatina (Türkiye saati +0300) donusturur."""
    slug_to_id = {ch["slug"]: ch["id"] for ch in channels}

    lines = ['<?xml version="1.0" encoding="UTF-8"?>']
    lines.append('<!DOCTYPE tv SYSTEM "https://raw.githubusercontent.com/iptv-org/epg/master/spec/xmltv.dtd">')
    lines.append(f'<tv generator-info-name="tr-iptv build.py" generator-info-url="https://github.com/admineren/tr-iptv">')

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

    now_turkey = datetime.now(TURKEY_TZ)
    today = now_turkey.date()

    prog_count = 0
    seen_progs = set()

    for slug, prog_list in sorted(schedules.items()):
        tvg_id = slug_to_id.get(slug)
        if not tvg_id:
            print(f"  [epg] UYARI: {slug} icin tvg_id bulunamadi, atlaniyor")
            continue

        # Zaman sirala
        prog_list.sort(key=lambda x: x[0])

        # Tarih atamasi:
        # Ilk program bugune ait
        # Eger bir programin saati bir oncekinden 7 saatten fazla geriye giderse
        # (ornegin 23:xx -> 00:xx), gun atlamis demektir
        entries = []
        current_date = today

        for i, (time_str, title) in enumerate(prog_list):
            h, m = map(int, time_str.split(":"))

            if i > 0:
                prev_h = int(prog_list[i-1][0].split(":")[0])
                # Gece yarisi gecisi: onceki >= 20 ve simdiki < 7
                if h < 7 and prev_h >= 20:
                    current_date += timedelta(days=1)
                # Sabah gecisi: onceki < 7 ve simdiki >= 7 (yeni gun)
                elif h >= 7 and prev_h < 7 and current_date == today:
                    # Ilk bloktaki sabah programlari bugun, gece gecenler yarin
                    pass

            dt = datetime(current_date.year, current_date.month, current_date.day,
                         h, m, 0, tzinfo=TURKEY_TZ)
            entries.append((dt, title))

        # Her programin bitisini bir sonraki programa gore belirle
        for i in range(len(entries)):
            start_dt, title = entries[i]

            if i + 1 < len(entries):
                end_dt = entries[i + 1][0]
            else:
                end_dt = start_dt + timedelta(minutes=30)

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

    return prog_count


def main():
    print("[build] tr-iptv build basliyor...")
    channels = load_channels()
    print(f"[build] {len(channels)} kanal yuklendi")

    build_m3u(channels)

    print("[epg] TRT yayin akisi sayfasi isleniyor...")
    html = fetch_html()
    schedules = extract_schedules(html)

    if schedules:
        prog_count = build_epg(channels, schedules)
        channels_with_epg = len(schedules)
        print(f"[epg] TOPLAM: {channels_with_epg}/{len(channels)} kanal, {prog_count} program")
        if channels_with_epg < len(channels):
            missing = [ch["name"] for ch in channels if ch["slug"] not in schedules]
            print(f"[epg] UYARI: Eksik kanallar: {', '.join(missing)}")
    else:
        print("[epg] EPG verisi alinamadi")


if __name__ == "__main__":
    main()
