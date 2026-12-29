#!/data/data/com.termux/files/usr/bin/bash
# tr-iptv cron runner — Termux ortaminda her 4 saatte bir calistir
# crontab ornegi:
#   0 */4 * * * /data/data/com.termux/files/home/projects/tr-iptv/scripts/cron.sh

set -e
cd "$(dirname "$0")/.."  # ~/projects/tr-iptv

LOG="$HOME/tr-iptv-cron.log"
echo "[$(date '+%Y-%m-%d %H:%M')] basliyor..." >> "$LOG"

# Pip gereksinimleri (cache'li)
pip install -q -r requirements.txt 2>/dev/null >> "$LOG"

# Build
python scripts/build.py >> "$LOG" 2>&1

# Degisiklik varsa commit + push
git add -A
if ! git diff --cached --quiet; then
    git commit -m "auto commit" --no-verify >> "$LOG" 2>&1
    git push >> "$LOG" 2>&1
    echo "  commit + push yapildi" >> "$LOG"
else
    echo "  degisiklik yok" >> "$LOG"
fi

echo "[$(date '+%Y-%m-%d %H:%M')] tamam." >> "$LOG"
