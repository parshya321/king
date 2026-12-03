#!/bin/sh
# Claimer runs only when its 3 variables are set. If it crashes it restarts by itself and the
# scraper is not touched. The scraper stays the main process (if it exits, Railway restarts both).
if [ -n "$BOT_TOKEN" ] && [ -n "$API_ID" ] && [ -n "$API_HASH" ]; then
  (
    cd /srv/claimer || exit 1
    while true; do
      /opt/py/bin/python -m app.main
      echo "[claimer] stopped, restarting in 5s"
      sleep 5
    done
  ) &
else
  echo "[claimer] BOT_TOKEN/API_ID/API_HASH not set, claimer is off"
fi
# Moviebot runs only when its variables are set. Own venv, own restart loop: it can never stop
# the scraper or the claimer.
if [ -n "$MB_MONGO_URI" ]; then
  (
    cd /srv/moviebot || exit 1
    while true; do
      /opt/mv/bin/python main.py
      echo "[moviebot] stopped, restarting in 10s"
      sleep 10
    done
  ) &
else
  echo "[moviebot] MB_MONGO_URI not set, moviebot is off"
fi
exec node index.js
