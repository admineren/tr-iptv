#!/usr/bin/env python3
"""tr-iptv build script: generates playlist.m3u and epg.xml from channels.json + TRT EPG API."""

import json, os, re, sys
from datetime import datetime, timezone, timedelta
from html.parser import HTMLParser
from xml.sax.saxutils import escape as xml_escape

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHANNELS_FILE = os.path.join(BASE_DIR, "channels.json")
M3U_FILE = os.path.join(BASE_DIR, "playlist.m3u")
EPG_FILE = os.path.join(BASE_DIR, "epg.xml")
EPG_URL = "https://raw.githubusercontent.com/admineren/tr-iptv/main/epg.xml"

# TRT1 EPG sayfasindan JSON cekmek icin URL
TRT1_EPG_URL = "https://www.trt1.com.tr/yayin-akisi"


def load_channels():
    with open(CHANNELS_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data["channels"]


def build_m3u(channels):
    lines = [
        '#EXTM3U',
        f'#PLAYLIST:tr-iptv (TRT Canli Yayinlari)',
        f'#EXTVLCOPT:network-caching=1000',
        f'#EXTINF:-1 tvg-url="{EPG_URL}",tr-iptv playlist',
    ]
    for ch in channels:
        tvg_logo = ch.get("tvg_logo", "")
        group = ch.get("group", "TRT")
        tvg_id = ch["id"]
        name = ch["name"]
        url = ch["stream_url"]
        lines.append(f'#EXTINF:-1 tvg-id="{tvg_id}" tvg-logo="{tvg_logo}" group-title="{group}",{name}')
        lines.append(url)
    content = "\n".join(lines) + "\n"
    with open(M3U_FILE, "w", encoding="utf-8") as f:
        f.write(content)
    print(f"[build] {M3U_FILE} yazildi ({len(channels)} kanal)")


def fetch_epg_data():
    """TRT1 yayin akisi sayfasindan EPG JSON verisini ceker."""
    import urllib.request, ssl
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(TRT1_EPG_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
        html = resp.read().decode("utf-8", errors="replace")
    # __NEXT_DATA__ JSON script'ini bul
    m = re.search(r'<script[^>]*>({"props":.*?})</script>', html, re.DOTALL)
    if not m:
        # Alternatif: son script etiketini dene
        scripts = re.findall(r'<script[^>]*>(.*?)</script>', html, re.DOTALL)
        for s in reversed(scripts):
            s = s.strip()
            if s.startswith("{"):
                m = re.search(r"^({.*})$", s, re.DOTALL)
                if m:
                    break
    if not m:
        print("[epg] UYARI: EPG JSON bulunamadi")
        return []
    data = json.loads(m.group(1))
    try:
        components = data["props"]["pageProps"]["pageComponents"]["componentData"]
    except (KeyError, TypeError):
        print("[epg] UYARI: EPG veri yapisina ulasilamadi")
        return []
    # TemplateStreamingDetailRow icindeki content'i bul
    epg_content = []
    for comp in components:
        if comp.get("type") == "TemplateRow":
            for row in comp.get("data", {}).get("rows", []):
                if row.get("type") == "TemplateStreamingDetailRow":
                    content = row.get("data", {}).get("content", [])
                    epg_content = content
    return epg_content


def build_epg(channels, epg_content):
    """EPG JSON verisini XMLTV formatina donusturur."""
    now = datetime.now(timezone.utc)
    
    # Slug -> tvg_id mapping
    slug_to_id = {}
    for ch in channels:
        # EPG'de slug field'i var
        slug_to_id[ch["slug"]] = ch["id"]
    
    lines = ['<?xml version="1.0" encoding="UTF-8"?>']
    lines.append('<!DOCTYPE tv SYSTEM "https://raw.githubusercontent.com/iptv-org/epg/master/spec/xmltv.dtd">')
    lines.append(f'<tv generator-info-name="tr-iptv build.py" generator-info-url="https://github.com/admineren/tr-iptv">')
    
    # Kanal tanimlari (channel elements)
    for ch in channels:
        logo = xml_escape(ch.get("tvg_logo", ""))
        name = xml_escape(ch["name"])
        lines.append(f'  <channel id="{ch["id"]}">')
        lines.append(f'    <display-name>{name}</display-name>')
        if logo:
            lines.append(f'    <icon src="{logo}"/>')
        lines.append(f'  </channel>')
    
    # Programlar (programme elements)
    prog_count = 0
    for day_entry in epg_content:
        for ch_entry in day_entry.get("tvChannels", []):
            slug = ch_entry.get("slug", "")
            tvg_id = slug_to_id.get(slug)
            if not tvg_id:
                # Basliktan eslestir
                title = ch_entry.get("title", "")
                for ch in channels:
                    if ch["name"] == title:
                        tvg_id = ch["id"]
                        break
            if not tvg_id:
                continue
            
            # Gecmis programlar
            for prog in ch_entry.get("past", []):
                title = xml_escape(prog.get("title", ""))
                desc = xml_escape(prog.get("synopsis", ""))
                st = prog.get("starttime", "")
                et = prog.get("endtime", "")
                if not st or not et:
                    continue
                # ISO -> XMLTV format: YYYYMMDDHHMMSS +0000
                try:
                    ds = datetime.fromisoformat(st.replace("Z", "+00:00"))
                    de = datetime.fromisoformat(et.replace("Z", "+00:00"))
                    st_str = ds.strftime("%Y%m%d%H%M%S") + " +0000"
                    et_str = de.strftime("%Y%m%d%H%M%S") + " +0000"
                except:
                    continue
                lines.append(f'  <programme start="{st_str}" stop="{et_str}" channel="{tvg_id}">')
                lines.append(f'    <title>{title}</title>')
                if desc and desc != title:
                    lines.append(f'    <desc>{desc}</desc>')
                lines.append(f'  </programme>')
                prog_count += 1
    
    lines.append('</tv>')
    content = "\n".join(lines) + "\n"
    with open(EPG_FILE, "w", encoding="utf-8") as f:
        f.write(content)
    print(f"[epg] {EPG_FILE} yazildi ({prog_count} program)")


def main():
    print("[build] tr-iptv build basliyor...")
    channels = load_channels()
    print(f"[build] {len(channels)} kanal yuklendi")
    
    # M3U olustur
    build_m3u(channels)
    
    # EPG verisini cek
    print("[epg] TRT yayin akisi sayfasi fetch ediliyor...")
    epg_content = fetch_epg_data()
    if epg_content:
        build_epg(channels, epg_content)
    else:
        print("[epg] EPG verisi alinamadi, XML olusturulmadi.")


if __name__ == "__main__":
    main()
