#!/usr/bin/env python3
"""tr-iptv build script: generates playlist.m3u, epg.xml and STATUS.md.
TRT EPG from trt.net.tr; other channels from tvyayinakisi.com via epg_slug field."""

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

# TRT EPG name -> slug mapping
TRT_NAME_TO_SLUG = {
    "TRT 1": "trt1", "TRT 2": "trt2", "TRT BELGESEL": "trtbelgesel",
    "TRT HABER": "trthaber", "TRT SPOR": "trtspor1", "TRT SPOR YILDIZ": "trtspor2",
    "TRT MÜZİK": "trtmuzik", "TRT ÇOCUK": "trtcocuk", "TRT DİYANET ÇOCUK": "trtdiyanetcocuk",
    "TRT TÜRK": "trtturk", "TRT AVAZ": "trtavaz", "TRT KURDÎ": "trtkurdi",
    "TRT WORLD": "trtworld", "TRT Genç": "trtgenc", "TRT ARABİ": "trtarabi",
    "TRT ARABI": "trtarabi", "TRT Arabiya": "trtarabi", "TRT EBA": "trteba-ortaokul",
}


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


def get_stream_info(subdomain, stream_url_override=None):
    """Get stream resolution info. Returns (res_str, has_higher, error_msg|None)."""
    import urllib.request, ssl
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    url = stream_url_override or f"https://{subdomain}.medya.trt.com.tr/master.m3u8"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10, context=ctx) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            if body.count("#EXTINF:") > 3:
                bw = re.findall(r"BANDWIDTH=(\d+)", body)
                ress = re.findall(r"RESOLUTION=(\d+)x(\d+)", body)
                if ress:
                    max_h = max(int(h) for w, h in ress)
                    return (f"{max_h}p", True, None) if max_h >= 1080 else (f"{max_h}p", False, None)
                if bw:
                    max_bw = max(int(b) for b in bw)
                    return ("1080p", True, None) if max_bw >= 5000000 else ("720p", False, None)
                return ("1080p", True, None)
            ress = re.findall(r"RESOLUTION=(\d+)x(\d+)", body)
            if not ress:
                return ("720p", False, None)
            max_h = max(int(h) for w, h in ress)
            has_1080 = any(int(h) >= 1080 for w, h in ress)
            if max_h >= 2160: return ("2160p", has_1080, None)
            if max_h >= 1080: return ("1080p", has_1080, None)
            if max_h >= 720: return ("720p", False, None)
            return (f"{max_h}p", False, None)
    except Exception as e:
        reason = str(e)
        if "404" in reason: reason = "HTTP 404"
        elif "403" in reason: reason = "HTTP 403"
        elif "timeout" in reason.lower(): reason = "Zaman asimi"
        elif "Name or service" in reason or "getaddrinfo" in reason: reason = "DNS cozulemedi"
        return ("HATA", False, reason)


def build_m3u(channels):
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
        max_res, has_higher, error_msg = get_stream_info(sub, stream_url_override)
        master_url = stream_url_override or f"https://{sub}.medya.trt.com.tr/master.m3u8"
        master_720_url = stream_url_720_override or (f"https://{sub}.medya.trt.com.tr/master_720.m3u8" if not stream_url_override else "")
        is_ok = error_msg is None
        if not is_ok:
            print(f"  [m3u] HATA: {name}: {error_msg}")
        res_label = f" ({max_res})"
        lines.append(f'#EXTINF:-1 tvg-id="{tvg_id}" tvg-logo="{logo}" group-title="{group}",{name}{res_label}')
        lines.append(master_url)
        if has_higher and master_720_url:
            lines.append(f'#EXTINF:-1 tvg-id="{tvg_id}" tvg-logo="{logo}" group-title="{group}",{name} (720p)')
            lines.append(master_720_url)
        channel_streams[slug] = {
            "master": master_url, "master_720": master_720_url if has_higher else None,
            "res": max_res, "ok": is_ok, "error": error_msg,
        }
    content = "\n".join(lines) + "\n"
    with open(M3U_FILE, "w", encoding="utf-8") as f:
        f.write(content)
    print(f"[m3u] {M3U_FILE} yazildi ({len(channels)} kanal)")
    return channel_streams


# ===================== EPG PARSERS =====================

def extract_trt_schedules(html):
    """Parse TRT yayin-akisi HTML."""
    schedules = {}
    channel_pattern = re.compile(
        r'<h2 class="card-texts">\s*(.+?)\s+Yayın Akışı\s*</h2>(.*?)(?=<h2 class="card-texts">|\Z)', re.DOTALL)
    seen_slugs = set()
    found = 0
    for m in channel_pattern.finditer(html):
        name_raw = m.group(1).strip()
        content = m.group(2)
        slug = TRT_NAME_TO_SLUG.get(name_raw)
        if not slug:
            for key, val in TRT_NAME_TO_SLUG.items():
                if key.lower() == name_raw.lower():
                    slug = val
                    break
        if not slug:
            continue
        prog_pattern = re.compile(
            r'livestream-time">\s*(\d+)[\.:](\d+)\s*</span>\s*'
            r'<span class="livestream-title">\s*(.*?)\s*</span>', re.DOTALL)
        progs = []
        for pm in prog_pattern.finditer(content):
            hh, mm, title = pm.group(1), pm.group(2), pm.group(3)
            title = title.replace("&quot;", "\"").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
            progs.append((f"{hh}:{mm}", title.strip()))
        if progs and slug not in seen_slugs:
            seen_slugs.add(slug)
            schedules[slug] = progs
            found += 1
            print(f"  [epg] TRT: {name_raw} ({slug}): {len(progs)} program")
    print(f"  [epg] TRT: {found} kanal")
    return schedules


def extract_tvyayinakisi_schedule(html):
    """Genel tvyayinakisi.com EPG ayrıştırıcısı — tüm kanallar aynı HTML yapısını kullanır.
    Structure per channel page:
      <li class="channel-flow-list__item">
        <div class="time"><time><strong>HH</strong>:MM</time></div>
        <div class="title">Program Adı <span>...</span></div>
      </li>
    Returns list of (time_str, title) tuples (haftanin tum gunleri)."""
    text = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.DOTALL)
    progs = []
    # Ana pattern
    pattern = re.compile(
        r'<div\s+class="time"[^>]*>.*?<time><strong>(\d{2})</strong>:(\d{2})</time>.*?</div>'
        r'.*?<div\s+class="title">\s*(.*?)\s*</div>', re.DOTALL)
    for m in pattern.finditer(text):
        hh, mm, title = m.group(1), m.group(2), m.group(3).strip()
        title = re.sub(r'<[^>]+>', '', title).strip()
        title = re.sub(r'\s{2,}', ' ', title).strip()
        title = _html.unescape(title)
        if title:
            progs.append((f"{hh}:{mm}", title))
    if not progs:
        # Fallback
        pattern2 = re.compile(
            r'<time><strong>(\d{2})</strong>:(\d{2})</time>.*?<div\s+class="title">\s*(.*?)\s*<span', re.DOTALL)
        for m in pattern2.finditer(text):
            hh, mm, title = m.group(1), m.group(2), m.group(3).strip()
            title = re.sub(r'<[^>]+>', '', title).strip()
            if title:
                progs.append((f"{hh}:{mm}", title))
    return progs


def fetch_tvyayinakisi_epg(channels):
    """Tek bir genel fonksiyon: epg_slug alanı olan tüm kanalların EPG'sini
    tvyayinakisi.com adresinden çeker. TRT kanallari burada atlanir (kendi parser'lari var)."""
    schedules = {}
    slug_to_id = {}
    for ch in channels:
        epg_slug = ch.get("epg_slug")
        if epg_slug:
            slug_to_id[epg_slug] = ch["id"]

    for epg_slug in sorted(slug_to_id.keys()):
        url = f"https://www.tvyayinakisi.com/{epg_slug}-yayin-akisi/"
        try:
            print(f"  [epg] tvyayinakisi: {epg_slug} -> {url}")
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
    slug_to_id = {ch["slug"]: ch["id"] for ch in channels}
    # epg_slug -> channel id mapping
    for ch in channels:
        es = ch.get("epg_slug")
        if es:
            slug_to_id[es] = ch["id"]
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
        slug = ch["slug"]
        if es and es in schedules:
            epg_ch_ids.add(cid)
        elif slug in schedules:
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


def main():
    import argparse
    parser = argparse.ArgumentParser(description="tr-iptv build script")
    parser.add_argument("--force-epg", action="store_true",
                        help="EPG onbelleğini zorla gecersiz kil ve yeniden cek")
    args = parser.parse_args()

    build_time = datetime.now(TURKEY_TZ)

    print("[build] tr-iptv build basliyor...")
    channels = load_channels()
    print(f"[build] {len(channels)} kanal yuklendi")

    # M3U her zaman yeniden olusur
    channel_streams = build_m3u(channels)

    # EPG akilli onbellekleme
    prog_count = 0
    schedules = {}
    epg_fresh = False

    if epg_cache_valid(force_epg=args.force_epg):
        epg_fresh = True
        prog_count = count_epg_programmes(EPG_FILE)
    else:
        # --- TRT EPG (orijinal TRT sayfasindan) ---
        print("[epg] TRT yayin akisi...")
        try:
            trt_html = fetch_url("https://www.trt.net.tr/yayin-akisi", timeout=30)
            trt_schedules = extract_trt_schedules(trt_html)
            schedules.update(trt_schedules)
        except Exception as e:
            print(f"  [epg] TRT HATA: {e}")

        # --- tvyayinakisi.com EPG (epg_slug alanina gore tum kanallar) ---
        print("[epg] tvyayinakisi.com (epg_slug)...")
        tvy_schedules = fetch_tvyayinakisi_epg(channels)
        schedules.update(tvy_schedules)

        if schedules:
            prog_count, _ = build_epg(channels, schedules)
        else:
            print("[epg] EPG verisi alinamadi")
            if os.path.isfile(EPG_FILE):
                prog_count = count_epg_programmes(EPG_FILE)
                print(f"[epg] Mevcut EPG korunuyor ({prog_count} program)")

    # STATUS.md
    build_status(channels, channel_streams, schedules, prog_count, epg_fresh, build_time)

    # Ozet
    if epg_fresh:
        ch_ids_in_epg = set()
        if os.path.isfile(EPG_FILE):
            with open(EPG_FILE, "r") as f:
                content = f.read()
            ch_ids_in_epg = set(re.findall(r'channel id="([^"]+)"', content))
        channels_with_epg = len(ch_ids_in_epg)
        missing = [ch["name"] for ch in channels if ch["id"] not in ch_ids_in_epg]
    else:
        epg_ch_ids_built = set()
        for ch in channels:
            cid = ch["id"]
            es = ch.get("epg_slug", "")
            slug = ch["slug"]
            if es and es in schedules:
                epg_ch_ids_built.add(cid)
            elif slug in schedules:
                epg_ch_ids_built.add(cid)
        channels_with_epg = len(epg_ch_ids_built)
        missing = [ch["name"] for ch in channels if ch["id"] not in epg_ch_ids_built]

    print(f"\n[build] OZET: {len(channels)} kanal, {prog_count} EPG programi, {channels_with_epg} kanal EPG'li")
    if missing:
        print(f"[build] UYARI: EPG'siz kanallar: {', '.join(missing)}")


if __name__ == "__main__":
    main()