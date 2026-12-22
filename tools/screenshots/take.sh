#!/bin/bash
# Takes the README screenshots with made-up data: tools/screenshots/take.sh [image]
# Runs the dashboard from this source tree in the IWYN image (default: mdehaas/iwyn:latest)
# and Firefox in jlesage/firefox, on a Docker network without internet access.
# The screenshots go to docs/screenshots.
set -u
HERE=$(cd "$(dirname "$0")" && pwd); SRC=$(cd "$HERE/../.." && pwd); OUT=$SRC/docs/screenshots
IMAGE=${1:-mdehaas/iwyn:latest}; FIREFOX=jlesage/firefox:latest; N=iwyn-screenshots
names="$N-app"
trap 'docker rm -fv $names >/dev/null 2>&1; docker network rm $N >/dev/null 2>&1' EXIT
docker network create --internal $N >/dev/null || exit 1
docker create --name $N-app --network $N -e TZ=Europe/Amsterdam -e WEBHOOK_URL=http://example.invalid/ \
  --entrypoint sh "$IMAGE" -c 'python3 /app/mock_data.py && python3 /app/server.py' >/dev/null || exit 1
# Docker cp instead of a mount, so this also works with Docker installed as a snap
tar -c -C "$SRC" $(cd "$SRC" && ls *.py) templates -C "$HERE" mock_data.py server.py | docker cp - $N-app:/app
docker start $N-app >/dev/null
for i in $(seq 100); do
  docker exec $N-app python3 -c "import urllib.request as u; u.urlopen('http://127.0.0.1:5000/health')" 2>/dev/null && break
  sleep .3
done
# shot <name> <width,height> <path> <dark: 0 or 1>
shot() {
  names="$names $N-$1"
  docker create --name $N-$1 --network $N --memory 1g --shm-size 256m -e HOME=/tmp -e TZ=Europe/Amsterdam -e LANG=en_GB.UTF-8 \
    --entrypoint sh $FIREFOX -c "mkdir -p /tmp/p; echo 'user_pref(\"ui.systemUsesDarkTheme\",$4);' >/tmp/p/user.js
      timeout 60 firefox --headless --no-remote --profile /tmp/p --window-size=$2 --screenshot /tmp/$1.png 'http://$N-app:5000/$3'" >/dev/null
  docker start -a $N-$1 >/dev/null 2>&1
  docker cp $N-$1:/tmp/$1.png - 2>/dev/null | tar -x -C "$OUT" || echo "No screenshot: $1"
}
mkdir -p "$OUT"
shot overview 1280,1330 '?t=overview#overview' 0
shot devices 1280,1200 '?t=devices#devices' 0
shot events 1280,900 '?t=events#events' 0
shot rename 1280,800 '?t=rename&rename=1#devices' 0
shot dark 1280,1000 '?t=dark&days=7&hover=1#overview' 1
shot mobile 390,1700 '?t=mobile#overview' 0
docker logs $N-app 2>&1 | grep -E 'RESULT|Error|Traceback'
