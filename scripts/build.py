#!/usr/bin/env python3
"""tr-iptv build script: generates playlist.m3u and epg.xml from channels.json + TRT EPG API."""

import json, os, re, sys
from datetime import datetime, timezone
from xml.sax.saxutils import escape as xml_escape

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHANNELS_FILE = os.path.join(BASE_DIR, "channels.json")
M3U_FILE = os.path.join(BASE_DIR, "playlist.m3u")
EPG_FILE = os.path.join(BASE_DIR, "epg.xml")
EPG_URL = "https://raw.githubusercontent.com/admineren/tr-iptv/main/epg.xml"

TRT1_EPG_URL = "https://www.trt1.com.tr/yayin-akisi"

TZ_OFFSET = "+0300"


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
            import re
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

        # En yuksek cozunurlugu bul
        max_res, has_higher = get_stream_resolution(sub)
        res_label = f" ({max_res})"

        master_url = f"https://{sub}.medya.trt.com.tr/master.m3u8"
        master_720_url = f"https://{sub}.medya.trt.com.tr/master_720.m3u8"

        # Ana kanal satiri (en yuksek cozunurluk)
        lines.append(f'#EXTINF:-1 tvg-id="{tvg_id}" tvg-logo="{logo}" group-title="{group}",{name}{res_label}')
        lines.append(master_url)

        # Eger en yuksek 720p'den buyukse, 720p yedek satir ekle
        if has_higher:
            lines.append(f'#EXTINF:-1 tvg-id="{tvg_id}" tvg-logo="{logo}" group-title="{group}",{name} (720p)')
            lines.append(master_720_url)

    content = "\n".join(lines) + "\n"
    with open(M3U_FILE, "w", encoding="utf-8") as f:
        f.write(content)
    channel_count = len(channels)
    print(f"[m3u] {M3U_FILE} yazildi ({channel_count} kanal)")


def fetch_epg_data():
    """TRT1 yayin akisi sayfasindaki gomulu JSON'dan tum kanal EPG verisini ceker."""
    import urllib.request, ssl
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(TRT1_EPG_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
        html = resp.read().decode("utf-8", errors="replace")

    # Son script etiketindeki buyuk JSON
    scripts = re.findall(r'<script[^>]*>(.*?)</script>', html, re.DOTALL)
    data = json.loads(scripts[-1].strip())  # sonuncu en buyuk JSON

    components = data["props"]["pageProps"]["pageComponents"]["componentData"]
    for comp in components:
        if comp.get("type") == "TemplateRow":
            for row in comp.get("data", {}).get("rows", []):
                if row.get("type") == "TemplateStreamingDetailRow":
                    return row.get("data", {}).get("content", [])
    return []


def build_epg(channels, epg_content):
    """EPG JSON verisini XMLTV formatina (Türkiye saati +0300) donusturur."""
    slug_to_id = {ch["slug"]: ch["id"] for ch in channels}
    slug_to_logo = {ch["slug"]: ch["tvg_logo"] for ch in channels}

    lines = ['<?xml version="1.0" encoding="UTF-8"?>']
    lines.append('<!DOCTYPE tv SYSTEM "https://raw.githubusercontent.com/iptv-org/epg/master/spec/xmltv.dtd">')
    lines.append(f'<tv generator-info-name="tr-iptv build.py" generator-info-url="https://github.com/admineren/tr-iptv">')

    # Kanal tanimlari
    for ch in channels:
        logo = xml_escape(ch["tvg_logo"])
        name = xml_escape(ch["name"])
        lines.append(f'  <channel id="{ch["id"]}">')
        lines.append(f'    <display-name>{name}</display-name>')
        if logo:
            lines.append(f'    <icon src="{logo}"/>')
        lines.append(f'  </channel>')

    # Programlar
    prog_count = 0
    seen_progs = set()

    for day_entry in epg_content:
        for ch_entry in day_entry.get("tvChannels", []):
            slug = ch_entry.get("slug", "")
            tvg_id = slug_to_id.get(slug)
            if not tvg_id:
                title = ch_entry.get("title", "")
                for ch in channels:
                    if ch["name"] == title:
                        tvg_id = ch["id"]
                        break
            if not tvg_id:
                continue

            for prog in ch_entry.get("past", []):
                title = xml_escape(prog.get("title", ""))
                desc = xml_escape(prog.get("synopsis", ""))
                st = prog.get("starttime", "")
                et = prog.get("endtime", "")
                if not st or not et:
                    continue

                # ISO -> XMLTV (+0300)
                try:
                    ds = datetime.fromisoformat(st.replace("Z", "+00:00"))
                    de = datetime.fromisoformat(et.replace("Z", "+00:00"))
                except:
                    continue

                st_str = ds.strftime("%Y%m%d%H%M%S") + " " + TZ_OFFSET
                et_str = de.strftime("%Y%m%d%H%M%S") + " " + TZ_OFFSET

                # Tekrar kontrolu
                dedup_key = f"{tvg_id}|{st_str}|{title}"
                if dedup_key in seen_progs:
                    continue
                seen_progs.add(dedup_key)

                lines.append(f'  <programme start="{st_str}" stop="{et_str}" channel="{tvg_id}">')
                lines.append(f'    <title>{title}</title>')
                if desc and desc != title:
                    lines.append(f'    <desc>{desc}</desc>')
                lines.append(f'  </programme>')
                prog_count += 1

    lines.append('</tv>')
    with open(EPG_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"[epg] {EPG_FILE} yazildi ({prog_count} program)")


def main():
    print("[build] tr-iptv build basliyor...")
    channels = load_channels()
    print(f"[build] {len(channels)} kanal yuklendi")

    build_m3u(channels)

    print("[epg] TRT yayin akisi sayfasi fetch ediliyor...")
    epg_content = fetch_epg_data()
    if epg_content:
        build_epg(channels, epg_content)
    else:
        print("[epg] EPG verisi alinamadi")


if __name__ == "__main__":
    main()
