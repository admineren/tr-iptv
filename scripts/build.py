#!/usr/bin/env python3
"""tr-iptv build script: generates playlist.m3u, epg.xml and STATUS.md from channels.json + TRT + Turkuvaz EPG."""

import json, os, re, sys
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

# Turkuvaz EPG slug -> channel id
TURKUVAZ_SCHEDULE_SLUGS = {
    "atv": "atv.tr",
    "ahaber": "ahaber.tr",
    "aspor": "aspor.tr",
    "a2tv": "a2tv.tr",
}

# Turkuvaz EPG URLs
TURKUVAZ_EPG_URLS = {
    "atv": "https://www.atv.com.tr/yayin-akisi",
    "ahaber": "https://www.ahaber.com.tr/yayinakisi",
    "aspor": "https://www.aspor.com.tr/yayin-akisi",
    "a2tv": "https://www.atv.com.tr/a2tv/yayin-akisi",
}

# Ek Turkuvaz kanallari EPG
EXTRA_EPG_URLS = {
    "atvavrupa": "https://www.atvavrupa.tv/yayin-akisi",
    "anews": "https://www.tvyayinakisi.com/a-news-yayin-akisi/",
    "apara": "https://www.apara.com.tr/yayin-akisi/2026/12/28",
}

EXTRA_SLUG_MAP = {
    "atvavrupa": None,  # stream bulunamadigi icin eklemiyoruz
    "anews": "anews.tr",
    "apara": "apara.tr",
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
    year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return datetime(year, month, day, tzinfo=TURKEY_TZ).date()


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
    else:
        print(f"[epg] Onbellekteki EPG {epg_date} tarihli (bugun: {today}), yeniden cekiliyor")
        return False


def fetch_url(url, timeout=30):
    """Fetch a URL and return text content."""
    import urllib.request, ssl
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return resp.read().decode("utf-8", errors="replace")


def get_stream_info(subdomain, stream_url_override=None):
    """Get stream resolution info. Returns (res_str, has_higher, error_msg|None).
    If stream_url_override is set, use it directly; else build from subdomain."""
    import urllib.request, ssl
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    if stream_url_override:
        url = stream_url_override
    else:
        url = f"https://{subdomain}.medya.trt.com.tr/master.m3u8"

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10, context=ctx) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            # Check if this is a media playlist (contains .ts segments) or master playlist
            if body.count("#EXTINF:") > 3:
                # This is a media playlist (direct stream like ATV)
                # Extract resolution from first segment or return "1080p"
                ress = re.findall(r"RESOLUTION=(\d+)x(\d+)", body)
                if not ress:
                    # Check for BANDWIDTH-based resolution guess
                    bw = re.findall(r"BANDWIDTH=(\d+)", body)
                    if bw:
                        max_bw = max(int(b) for b in bw)
                        if max_bw >= 5000000:
                            return "1080p", True, None
                        elif max_bw >= 2000000:
                            return "720p", False, None
                    return "1080p", True, None
                max_h = max(int(h) for w, h in ress)
                has_1080 = any(int(h) >= 1080 for w, h in ress)
                if max_h >= 2160:
                    return "2160p", has_1080, None
                elif max_h >= 1080:
                    return "1080p", has_1080, None
                elif max_h >= 720:
                    return "720p", False, None
                return f"{max_h}p", False, None
            else:
                # Master playlist with variant streams
                ress = re.findall(r"RESOLUTION=(\d+)x(\d+)", body)
                if not ress:
                    return "720p", False, None
                max_h = max(int(h) for w, h in ress)
                has_1080 = any(int(h) >= 1080 for w, h in ress)
                if max_h >= 2160:
                    return "2160p", has_1080, None
                elif max_h >= 1440:
                    return "1440p", has_1080, None
                elif max_h >= 1080:
                    return "1080p", has_1080, None
                elif max_h >= 720:
                    return "720p", False, None
                return f"{max_h}p", False, None
    except Exception as e:
        reason = str(e)
        if "404" in reason:
            reason = "HTTP 404 (stream bulunamadi)"
        elif "403" in reason:
            reason = "HTTP 403 (erişim engellendi)"
        elif "timeout" in reason.lower():
            reason = "Zaman asimi (timeout)"
        elif "Name or service not known" in reason or "getaddrinfo" in reason:
            reason = "DNS cozulemedi"
        return "HATA", False, reason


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

        # Build URLs
        if stream_url_override:
            master_url = stream_url_override
            master_720_url = stream_url_720_override or ""
        else:
            master_url = f"https://{sub}.medya.trt.com.tr/master.m3u8"
            master_720_url = f"https://{sub}.medya.trt.com.tr/master_720.m3u8"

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
            "master": master_url,
            "master_720": master_720_url if has_higher else None,
            "res": max_res,
            "ok": is_ok,
            "error": error_msg,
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


def extract_atv_schedule(html):
    """Parse atv.com.tr/yayin-akisi HTML.
    Structure: <span class="time"><em>08<em>: 00</em></em></span> ... <h3>Program Adı</h3>"""
    progs = []
    # ATV has broken HTML: <em>08<em>: 00</em></em> - fix by extracting text
    # Pattern: <span class="time "><em>08<em>: 00</em></em></span> ... <h3>Program Adı</h3>
    pattern = re.compile(
        r'<span\s+class="time\s*">\s*<em>\s*(\d+)\s*<em>\s*:\s*(\d+)\s*</em>\s*</em>\s*</span>'
        r'(?:.*?)<h3>(.*?)</h3>', re.DOTALL)
    for m in pattern.finditer(html):
        hh, mm, title = m.group(1), m.group(2), m.group(3).strip()
        title = title.replace("&#252;", "ü").replace("&#39;", "'").replace("&amp;", "&")
        title = title.replace("&#214;", "Ö").replace("&#231;", "ç").replace("&#199;", "Ç")
        progs.append((f"{hh}:{mm}", title))
    # Also try simpler pattern (some ATV schedule entries use different structure)
    if len(progs) < 5:
        pattern2 = re.compile(
            r'<span\s+class="time[^"]*">\s*<em>\s*(\d+)\s*<em>\s*:\s*(\d+).*?</span>'
            r'(?:.*?)<h3>\s*(.*?)\s*</h3>', re.DOTALL)
        progs2 = []
        for m in pattern2.finditer(html):
            hh, mm, title = m.group(1), m.group(2), m.group(3).strip()
            progs2.append((f"{hh}:{mm}", title))
        if len(progs2) > len(progs):
            progs = progs2
    return progs


def extract_aspor_schedule(html):
    """Parse aspor.com.tr/yayin-akisi HTML.
    Structure: <li data-time-start="2026-12-27T08:00:00" ...>
      <span class="tmd-broadcastList__programItem__time"> 08:00 </span>
      <span class="tmd-broadcastList__programItem__name"> Program Adı </span>"""
    progs = []
    pattern = re.compile(
        r'<li[^>]*data-time-start="([^"]+)"[^>]*>'
        r'.*?tmd-broadcastList__programItem__time[^>]*>\s*(\d{2}:\d{2})\s*</span>'
        r'.*?tmd-broadcastList__programItem__name[^>]*>\s*(.*?)\s*<span', re.DOTALL)
    for m in pattern.finditer(html):
        time_str = m.group(2).strip()
        title = m.group(3).strip()
        title = title.replace("&#x15E;", "Ş").replace("&#x130;", "İ").replace("&#x131;", "ı")
        title = title.replace("&#39;", "'").replace("&amp;", "&")
        progs.append((time_str, title))

    # Temizlik: baslik icindeki "ŞİMDİ İZLE" vb. artiklari kaldir
    cleaned = []
    for ts, title in progs:
        title = re.sub(r'\s{2,}', ' ', title).strip()
        title = re.sub(r'\s*ŞİMDİ\s*(İZLE|YAYINDA)\s*$', '', title).strip()
        title = re.sub(r'\s*Canlı\s*$', '', title).strip()
        title = re.sub(r'\s*Bant\s*$', '', title).strip()
        title = re.sub(r'\s*&#x15E;&#x130;MD&#x130;\s*(&#x130;ZLE|YAYINDA)\s*$', '', title).strip()
        cleaned.append((ts, title))
    progs = cleaned

    # Also try data-time-start based approach for more reliability
    if len(progs) < 5:
        pattern2 = re.compile(
            r'<li[^>]*data-time-start="([^"]+)"[^>]*>'
            r'.*?tmd-broadcastList__programItem__time[^>]*>\s*(\d{2}:\d{2})\s*</span>'
            r'.*?tmd-broadcastList__programItem__name[^>]*>\s*(.*?)\s*</span>', re.DOTALL)
        progs2 = []
        for m in pattern2.finditer(html):
            time_str = m.group(2).strip()
            title = m.group(3).strip()
            progs2.append((time_str, title))
        if len(progs2) > len(progs):
            progs = progs2
    return progs


def extract_a2tv_schedule(html):
    """Parse atv.com.tr/a2tv/yayin-akisi HTML.
    Structure: <div class="item" data-streamingdate="20261228">
      <div class="time">07:00</div>
      <div class="streaming-item">...<h3>KERTENKELE</h3>...</div>
    </div>"""
    progs = []
    today_str = datetime.now(TURKEY_TZ).strftime("%Y%m%d")
    pattern = re.compile(
        r'<div\s+class="item"[^>]*data-streamingdate="(\d{8})"[^>]*>'
        r'.*?<div\s+class="time">\s*(\d{2}:\d{2})\s*</div>'
        r'.*?<h3>\s*(.*?)\s*</h3>', re.DOTALL)
    for m in pattern.finditer(html):
        date_str = m.group(1)
        if date_str != today_str:
            continue
        time_str = m.group(2).strip()
        title = m.group(3).strip()
        progs.append((time_str, title))
    return progs


def extract_atvavrupa_schedule(html):
    """Parse atvavrupa.tv/yayin-akisi HTML.
    Structure: <a class="time" href="...">06: 00</a> ... <h3>Program Adı</h3>"""
    progs = []
    pattern = re.compile(
        r'<a\s+class="time"[^>]*>\s*(\d{2})\s*:\s*(\d{2})\s*</a>'
        r'(?:.*?)<h3>(.*?)</h3>', re.DOTALL)
    for m in pattern.finditer(html):
        hh, mm, title = m.group(1), m.group(2), m.group(3).strip()
        progs.append((f"{hh}:{mm}", title))
    return progs


def extract_anews_schedule(html):
    """Parse tvyayinakisi.com/a-news-yayin-akisi/ HTML.
    Structure: <li class="channel-flow-list__item">
      <div class="time"><time><strong>00</strong>:00</time></div>
      <div class="title">Newsdesk <span>...</span></div></li>"""
    progs = []
    # First remove scripts
    text = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.DOTALL)
    pattern = re.compile(
        r'<div\s+class="time"[^>]*>.*?<time><strong>(\d{2})</strong>:(\d{2})</time>.*?</div>'
        r'.*?<div\s+class="title">\s*(.*?)\s*<span', re.DOTALL)
    for m in pattern.finditer(html):
        hh, mm, title = m.group(1), m.group(2), m.group(3).strip()
        title = re.sub(r'<[^>]+>', '', title).strip()
        progs.append((f"{hh}:{mm}", title))
    if not progs:
        # Simpler fallback
        pattern2 = re.compile(
            r'<div\s+class="time"[^>]*>.*?<time><strong>(\d{2})</strong>:(\d{2})</time>.*?</div>'
            r'.*?<div\s+class="title">\s*(.*?)\s*</div>', re.DOTALL)
        for m in pattern2.finditer(html):
            hh, mm, title = m.group(1), m.group(2), m.group(3).strip()
            title = re.sub(r'<[^>]+>', '', title).strip()
            progs.append((f"{hh}:{mm}", title))
    return progs


def extract_apara_schedule(html):
    """Parse apara.com.tr/yayin-akisi/... HTML.
    Structure: <li><span class="time">01:00</span> <span class="program">SIR KÜPÜ</span></li>"""
    progs = []
    pattern = re.compile(
        r'<span\s+class="time">\s*(\d{2}:\d{2})\s*</span>\s*<span\s+class="program">\s*(.*?)\s*</span>', re.DOTALL)
    for m in pattern.finditer(html):
        time_str = m.group(1).strip()
        title = m.group(2).strip()
        progs.append((time_str, title))
    return progs


def extract_teve2_schedule(html):
    """Parse teve2.com.tr/yayin-akisi HTML.
    Structure per day tab: <div id="pazartesi"...> then
    <li class="list-group-item list-schedule">
      <span class="time">06:00</span>
      <a class="first-row">Program Adı</a>
    </li>"""
    import html as _html
    DAY_NAMES = ["pazartesi", "sali", "carsamba", "persembe", "cuma", "cumartesi", "pazar"]
    today_idx = datetime.now(TURKEY_TZ).weekday()  # Monday=0
    today_name = DAY_NAMES[today_idx]
    # Tum tab-panelleri bul
    tab_pattern = re.compile(
        r'<div[^>]*id="(%s)"[^>]*role="tabpanel"[^>]*>(.*?)</div>\s*</div>\s*</div>' % '|'.join(DAY_NAMES),
        re.DOTALL)
    progs = []
    for m in tab_pattern.finditer(html):
        day_id = m.group(1)
        content = m.group(2)
        if day_id != today_name:
            continue
        # Her program satiri
        item_pattern = re.compile(
            r'<span\s+class="time">\s*(\d{2}:\d{2})\s*</span>'
            r'.*?<a[^>]*class="first-row"[^>]*>\s*(.*?)\s*</a>', re.DOTALL)
        for im in item_pattern.finditer(content):
            time_str = im.group(1).strip()
            title = im.group(2).strip()
            title = _html.unescape(title)
            title = re.sub(r'\s{2,}', ' ', title).strip()
            progs.append((time_str, title))
        if progs:
            print(f"  [epg] Teve2 ({day_id}): {len(progs)} program")
            for t, p in progs[:3]:
                print(f"      {t} -> {p}")
        break  # sadece bugunu al
    return progs


def extract_dreamturk_schedule(html):
    """Parse dreamturk.com.tr/yayin-akisi HTML.
    Structure per day: <div class="tab-pane" id="pazartesi"...>
      <ul class="schedule-list">
        <li><div class="hour">07:00</div><div class="desc"><a>Program</a></div></li>
      </ul>"""
    import html as _html
    DAY_NAMES = ["pazartesi", "sali", "carsamba", "persembe", "cuma", "cumartesi", "pazar"]
    today_idx = datetime.now(TURKEY_TZ).weekday()
    today_name = DAY_NAMES[today_idx]
    tab_pattern = re.compile(
        r'<div[^>]*class="tab-pane[^"]*"[^>]*id="(%s)"[^>]*>(.*?)</div>\s*</div>\s*</div>' % '|'.join(DAY_NAMES),
        re.DOTALL)
    progs = []
    for m in tab_pattern.finditer(html):
        day_id = m.group(1)
        content = m.group(2)
        if day_id != today_name:
            continue
        item_pattern = re.compile(
            r'<div\s+class="hour">\s*(\d{2}:\d{2})\s*</div>'
            r'.*?<div\s+class="desc">.*?<a[^>]*>\s*(.*?)\s*</a>', re.DOTALL)
        # Dream Turk'ta bazen <a> tag'i yok, dogrudan <img alt="Title"> veya metin var
        if len(progs) < 3:
            item_pattern2 = re.compile(
                r'<div\s+class="hour">\s*(\d{2}:\d{2})\s*</div>'
                r'.*?<div\s+class="desc">.*?<img[^>]*alt="([^"]+)"[^>]*/>', re.DOTALL)
            for im in item_pattern2.finditer(content):
                time_str = im.group(1).strip()
                title = im.group(2).strip()
                title = _html.unescape(title)
                title = re.sub(r'\s{2,}', ' ', title).strip()
                if title:
                    progs.append((time_str, title))
        for im in item_pattern.finditer(content):
            time_str = im.group(1).strip()
            title = im.group(2).strip()
            title = _html.unescape(title)
            title = re.sub(r'\s{2,}', ' ', title).strip()
            if title:
                progs.append((time_str, title))
        if progs:
            print(f"  [epg] Dream Türk ({day_id}): {len(progs)} program")
            for t, p in progs[:3]:
                print(f"      {t} -> {p}")
        break
    return progs


def extract_tvyayinakisi_schedule(html):
    """Genel tvyayinakisi.com EPG ayrıştırıcısı — tüm kanallarda aynı HTML yapısı.
    Structure: <li class="channel-flow-list__item">
      <div class="time"><time><strong>HH</strong>:MM</time></div>
      <div class="title">Program Adı <span>...</span></div>
    </li>"""
    import html as _html
    # Remove scripts
    text = re.sub(r'<script[^>]*>.*?</script>', '', html, flags=re.DOTALL)
    progs = []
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
        # Fallback: strong:time + title
        pattern2 = re.compile(
            r'<time><strong>(\d{2})</strong>:(\d{2})</time>.*?<div\s+class="title">\s*(.*?)\s*<span', re.DOTALL)
        for m in pattern2.finditer(text):
            hh, mm, title = m.group(1), m.group(2), m.group(3).strip()
            title = re.sub(r'<[^>]+>', '', title).strip()
            if title:
                progs.append((f"{hh}:{mm}", title))
    return progs


def fetch_turkuvaz_epg():
    """Fetch Turkuvaz EPG from all sources and return slug->progs mapping."""
    all_schedules = {}

    for slug, url in TURKUVAZ_EPG_URLS.items():
        try:
            print(f"  [epg] Turkuvaz: {slug} -> {url}")
            html = fetch_url(url, timeout=15)
            print(f"    HTML {len(html)} karakter")

            if slug == "atv":
                progs = extract_atv_schedule(html)
            elif slug == "ahaber":
                progs = extract_aspor_schedule(html)
            elif slug == "aspor":
                progs = extract_aspor_schedule(html)
            elif slug == "a2tv":
                progs = extract_a2tv_schedule(html)
            else:
                progs = []

            if progs:
                all_schedules[slug] = progs
                print(f"    {slug}: {len(progs)} program")
                for t, p in progs[:3]:
                    print(f"      {t} -> {p}")
            else:
                print(f"    {slug}: program bulunamadi")

        except Exception as e:
            print(f"    {slug}: HATA - {e}")

    # Extra Turkuvaz EPG sources
    for slug, url in EXTRA_EPG_URLS.items():
        tvg_id = EXTRA_SLUG_MAP.get(slug)
        if tvg_id is None:
            continue  # skip channels without stream
        try:
            print(f"  [epg] Extra: {slug} -> {url}")
            html = fetch_url(url, timeout=15)
            print(f"    HTML {len(html)} karakter")

            if slug == "atvavrupa":
                progs = extract_atvavrupa_schedule(html)
            elif slug == "anews":
                progs = extract_anews_schedule(html)
            elif slug == "apara":
                progs = extract_apara_schedule(html)
            else:
                progs = []

            if progs:
                all_schedules[slug] = progs
                print(f"    {slug}: {len(progs)} program")
                for t, p in progs[:3]:
                    print(f"      {t} -> {p}")
            else:
                print(f"    {slug}: program bulunamadi")

        except Exception as e:
            print(f"    {slug}: HATA - {e}")

    return all_schedules


# ===================== Demirören Medya EPG Parsers =====================

DEMIROREN_EPG_URLS = {
    "kanald": "https://www.kanald.com.tr/yayin-akisi",
    "teve2": "https://www.teve2.com.tr/yayin-akisi",
    "dreamturk": "https://www.dreamturk.com.tr/yayin-akisi",
    # cnnturk kendi sayfasinda JS ile yukleniyor, tvyayinakisi.com uzerinden cozulecek
}

DEMIROREN_SLUG_MAP = {
    "kanald": "kanald.tr",
    "cnnturk": "cnnturk.tr",
    "teve2": "teve2.tr",
    "dreamturk": "dreamturk.tr",
    "eurod": "eurod.tr",
}

# tvyayinakisi.com EPG URL'leri — tum kanallar ayni HTML yapisini kullanir
TVYAYINAKISI_EPG_URLS = {
    "cnnturk": "https://www.tvyayinakisi.com/cnn-turk-yayin-akisi/",
    "eurod": "https://www.tvyayinakisi.com/euro-d-yayin-akisi/",
}


def extract_kanald_schedule(html):
    """Parse kanald.com.tr/yayin-akisi HTML.
    Kanal D uses: <div data-time="07:00">...<a href="/program-adi">...<figure>...</figure></a>...</div>
    Title comes from the href path slug, converted to title case."""
    progs = []

    # Pattern: data-time="HH:MM" ... <a href="/slug"> ... </a>
    pattern = re.compile(
        r'data-time=\"(\d{2}:\d{2})\"[^>]*>.*?<a href=\"([^\"]+)\"[^>]*>.*?</a>', re.DOTALL)
    for m in pattern.finditer(html):
        time_str = m.group(1)
        href = m.group(2)
        # Extract title from href: /program-adi -> Program Adi
        slug = href.strip('/').rsplit('/', 1)[-1]
        title = slug.replace('-', ' ').replace('_', ' ').title()
        # Also look for a figcaption or alt text inside the link
        link_content = m.group(0)
        figcap = re.search(r'<figcaption[^>]*>\s*(.*?)\s*</figcaption>', link_content, re.DOTALL)
        if figcap:
            alt_title = re.sub(r'<[^>]+>', '', figcap.group(1)).strip()
            if alt_title:
                title = alt_title
        else:
            alt_m = re.search(r'alt=\"([^\"]+)\"', link_content)
            if alt_m and alt_m.group(1).strip():
                title = alt_m.group(1).strip()
        # Clean HTML entities - comprehensive
        import html as _html
        title = _html.unescape(title)
        # Fix common leftover entities
        title = title.replace('&#xDC;', 'Ü').replace('&#xE7;', 'ç').replace('&#x131;', 'ı')
        title = title.replace('&#x15F;', 'ş').replace('&#x11F;', 'ğ').replace('&#x130;', 'İ')
        title = title.replace('&#x6F;', 'ö')
        # Remove inline time and "YAYINDA" artifacts
        title = re.sub(r'\s+\d{2}:\d{2}\s+YAYINDA\s*$', '', title)
        title = re.sub(r'\s+YAYINDA\s*$', '', title)
        title = re.sub(r'\s{2,}', ' ', title).strip()
        progs.append((time_str, title))

    # If no results, try simpler time + text extraction
    if len(progs) < 3:
        pattern2 = re.compile(
            r'data-time=\"(\d{2}:\d{2})\"[^>]*>.*?<a[^>]*href=\"([^\"]+)\"[^>]*>', re.DOTALL)
        seen = set()
        for m in pattern2.finditer(html):
            time_str = m.group(1)
            href = m.group(2)
            dedup = f"{time_str}|{href}"
            if dedup in seen:
                continue
            seen.add(dedup)
            slug = href.strip('/').rsplit('/', 1)[-1]
            title = slug.replace('-', ' ').replace('_', ' ').title()
            progs.append((time_str, title))

    return progs


def extract_cnnturk_schedule(html):
    """Parse cnnturk.com/yayin-akisi HTML.
    Structure varies but usually <li><span class="hour">08:00</span><span class="program">Haber</span></li>
    or schedule table entries."""
    progs = []

    # Pattern 1: hour + program class
    pattern1 = re.compile(
        r'<span[^>]*class="[^"]*(?:hour|time|clock)[^"]*"[^>]*>\s*(\d{2})[.:](\d{2})\s*</span>'
        r'(?:.*?)<span[^>]*class="[^"]*(?:program|title|name)[^"]*"[^>]*>\s*(.*?)\s*</span>', re.DOTALL)
    for m in pattern1.finditer(html):
        hh, mm, title = m.group(1), m.group(2), m.group(3).strip()
        title = re.sub(r'<[^>]+>', '', title).strip()
        title = re.sub(r'\s{2,}', ' ', title)
        progs.append((f"{hh}:{mm}", title))

    # Pattern 2: table rows
    if len(progs) < 5:
        pattern2 = re.compile(
            r'<tr[^>]*>.*?<td[^>]*>\s*(\d{2})[.:](\d{2})\s*</td>'
            r'.*?<td[^>]*>\s*(.*?)\s*</td>', re.DOTALL)
        for m in pattern2.finditer(html):
            hh, mm, title = m.group(1), m.group(2), m.group(3).strip()
            title = re.sub(r'<[^>]+>', '', title).strip()
            progs.append((f"{hh}:{mm}", title))

    # Pattern 3: Generic li-based with time in strong/span
    if len(progs) < 5:
        pattern3 = re.compile(
            r'<li[^>]*>.*?<strong[^>]*>\s*(\d{2})[.:](\d{2})\s*</strong>'
            r'.*?(?:<p>|<span>|<a[^>]*>)\s*(.*?)\s*(?:</p>|</span>|</a>)', re.DOTALL)
        for m in pattern3.finditer(html):
            hh, mm, title = m.group(1), m.group(2), m.group(3).strip()
            title = re.sub(r'<[^>]+>', '', title).strip()
            title = re.sub(r'\s{2,}', ' ', title)
            if len(title) > 5:
                progs.append((f"{hh}:{mm}", title))

    return progs


# (extract_teve2_schedule ve extract_dreamturk_schedule yukarıda
# extract_teve2_schedule ve extract_dreamturk_schedule olarak yeniden tanımlandı)


def fetch_demiroren_epg():
    """Fetch Demirören Medya EPG from all sources and return slug->progs mapping.
    Kaynaklar:
      - kanald: kanald.com.tr/yayin-akisi (data-time + href parser)
      - teve2: teve2.com.tr/yayin-akisi (list-group-item + first-row parser)
      - dreamturk: dreamturk.com.tr/yayin-akisi (schedule-list + hour parser)
      - cnnturk: tvyayinakisi.com/cnn-turk-yayin-akisi/ (generic channel-flow parser)
      - eurod: tvyayinakisi.com/euro-d-yayin-akisi/ (generic channel-flow parser)"""
    all_schedules = {}

    # 1. Kendi sayfalarindan Demirören kanallari
    for slug, url in DEMIROREN_EPG_URLS.items():
        try:
            print(f"  [epg] Demirören: {slug} -> {url}")
            html = fetch_url(url, timeout=15)
            print(f"    HTML {len(html)} karakter")

            if slug == "kanald":
                progs = extract_kanald_schedule(html)
            elif slug == "teve2":
                progs = extract_teve2_schedule(html)
            elif slug == "dreamturk":
                progs = extract_dreamturk_schedule(html)
            else:
                progs = []

            if progs:
                all_schedules[slug] = progs
                print(f"    {slug}: {len(progs)} program")
                for t, p in progs[:3]:
                    print(f"      {t} -> {p}")
            else:
                print(f"    {slug}: program bulunamadi")

        except Exception as e:
            print(f"    {slug}: HATA - {e}")

    # 2. tvyayinakisi.com uzerinden CNN Turk ve Euro D
    for slug, url in TVYAYINAKISI_EPG_URLS.items():
        try:
            print(f"  [epg] tvyayinakisi: {slug} -> {url}")
            html = fetch_url(url, timeout=15)
            print(f"    HTML {len(html)} karakter")
            progs = extract_tvyayinakisi_schedule(html)
            if progs:
                all_schedules[slug] = progs
                print(f"    {slug}: {len(progs)} program")
                for t, p in progs[:3]:
                    print(f"      {t} -> {p}")
            else:
                print(f"    {slug}: program bulunamadi")
        except Exception as e:
            print(f"    {slug}: HATA - {e}")

    return all_schedules


# ===================== TRT Arabi EPG (JSON API) =====================

TRT_ARABI_API_URL = "https://etelevizyon.trt.net.tr/TRT.etelevizyon/api/Schedule/GetPlannedSchedulesWithActualDate"
TRT_ARABI_CHANNEL_ID = 31


def fetch_trtarabi_epg():
    """Fetch TRT Arabi EPG from etelevizyon API.
    API: GetPlannedSchedulesWithActualDate?channelId=31&date=YYYY-MM-DD
    Returns list of (time_str, title) tuples."""
    today_str = datetime.now(TURKEY_TZ).strftime("%Y-%m-%d")
    url = f"{TRT_ARABI_API_URL}?channelId={TRT_ARABI_CHANNEL_ID}&date={today_str}"
    print(f"  [epg] TRT Arabi API: {url}")
    try:
        import urllib.request, ssl, json
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15, context=ctx) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print(f"    HATA: {e}")
        return {}

    if not isinstance(data, list) or not data:
        print(f"    Veri bulunamadi")
        return {}

    progs = []
    for item in data:
        dt_str = item.get("planDateTimeLocal", "")
        title = item.get("programName", "") or item.get("comment", "")
        if not dt_str or not title:
            continue
        try:
            dt = datetime.fromisoformat(dt_str)
            time_str = dt.strftime("%H:%M")
            progs.append((time_str, title))
        except:
            continue

    print(f"    {len(progs)} program")
    for t, p in progs[:3]:
        print(f"      {t} -> {p}")

    return {"trtarabi": progs} if progs else {}


def build_epg(channels, schedules, today=None):
    """Program listesini XMLTV formatina (Türkiye saati +0300) donusturur."""
    slug_to_id = {ch["slug"]: ch["id"] for ch in channels}
    now_turkey = datetime.now(TURKEY_TZ)
    if today is None:
        today = now_turkey.date()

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

    prog_count = 0
    seen_progs = set()

    for slug, prog_list in sorted(schedules.items()):
        tvg_id = slug_to_id.get(slug)
        if not tvg_id:
            # Try reverse lookup by slug -> id via channel id mapping
            for ch in channels:
                if ch["slug"] == slug:
                    tvg_id = ch["id"]
                    break
        if not tvg_id:
            # For Turkuvaz slugs, use direct mapping
            if slug in TURKUVAZ_SCHEDULE_SLUGS:
                tvg_id = TURKUVAZ_SCHEDULE_SLUGS[slug]
        if not tvg_id:
            # For extra slugs
            if slug in EXTRA_SLUG_MAP:
                tvg_id = EXTRA_SLUG_MAP[slug]
        if not tvg_id:
            if slug in DEMIROREN_SLUG_MAP:
                tvg_id = DEMIROREN_SLUG_MAP[slug]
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
    return prog_count, today


def build_status(channels, channel_streams, schedules, prog_count, epg_fresh, build_time):
    now_turkey = datetime.now(TURKEY_TZ)
    total = len(channels)

    epg_ch_ids = set()
    for slug, _ in schedules.items():
        for ch in channels:
            if ch["slug"] == slug:
                epg_ch_ids.add(ch["id"])
        if slug in TURKUVAZ_SCHEDULE_SLUGS:
            epg_ch_ids.add(TURKUVAZ_SCHEDULE_SLUGS[slug])
        if slug in EXTRA_SLUG_MAP and EXTRA_SLUG_MAP[slug]:
            epg_ch_ids.add(EXTRA_SLUG_MAP[slug])
        if slug in DEMIROREN_SLUG_MAP:
            epg_ch_ids.add(DEMIROREN_SLUG_MAP[slug])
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
        # --- TRT EPG ---
        print("[epg] TRT yayin akisi...")
        try:
            trt_html = fetch_url("https://www.trt.net.tr/yayin-akisi", timeout=30)
            trt_schedules = extract_trt_schedules(trt_html)
            schedules.update(trt_schedules)
        except Exception as e:
            print(f"  [epg] TRT HATA: {e}")

        # --- Turkuvaz EPG ---
        print("[epg] Turkuvaz yayin akisi...")
        turkuvaz_schedules = fetch_turkuvaz_epg()
        schedules.update(turkuvaz_schedules)

        # --- Demirören Medya EPG ---
        print("[epg] Demirören Medya yayin akisi...")
        demiroren_schedules = fetch_demiroren_epg()
        schedules.update(demiroren_schedules)

        # --- TRT Arabi EPG (JSON API) ---
        print("[epg] TRT Arabi API...")
        trtarabi_schedules = fetch_trtarabi_epg()
        schedules.update(trtarabi_schedules)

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
        for slug in schedules:
            for ch in channels:
                if ch["slug"] == slug:
                    epg_ch_ids_built.add(ch["id"])
            if slug in TURKUVAZ_SCHEDULE_SLUGS:
                epg_ch_ids_built.add(TURKUVAZ_SCHEDULE_SLUGS[slug])
            if slug in DEMIROREN_SLUG_MAP:
                epg_ch_ids_built.add(DEMIROREN_SLUG_MAP[slug])
        channels_with_epg = len(epg_ch_ids_built)
        missing = [ch["name"] for ch in channels if ch["id"] not in epg_ch_ids_built]

    print(f"\n[build] OZET: {len(channels)} kanal, {prog_count} EPG programi, {channels_with_epg} kanal EPG'li")
    if missing:
        print(f"[build] UYARI: EPG'siz kanallar: {', '.join(missing)}")


if __name__ == "__main__":
    main()
