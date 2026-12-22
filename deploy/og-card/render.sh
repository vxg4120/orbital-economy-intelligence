#!/bin/sh
# Re-render a share card (1200x630):
#   render.sh        card.html -> deploy/landing/og.png, the consulting pages
#   render.sh lab    lab.html  -> deploy/landing/og-lab.png, /lab/, /fun/ and /splitstep/
# Then set the ?v= date behind the picture's URL on the pages that name it: chats and feeds keep a
# picture by its URL and would go on showing the old one.
# CHROME names the browser anywhere but on a Mac with Chrome in its usual place.
set -e
cd "$(dirname "$0")"
case "${1:-}" in
  "") card=card.html out=og.png ;;
  lab) card=lab.html out=og-lab.png ;;
  *) echo "usage: render.sh [lab]" >&2; exit 2 ;;
esac
"${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}" --headless=new --disable-gpu --hide-scrollbars \
  --force-device-scale-factor=1 --window-size=1200,630 --allow-file-access-from-files \
  --virtual-time-budget=3000 --screenshot="$PWD/../landing/$out" "file://$PWD/$card"
