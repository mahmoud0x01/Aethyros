#!/bin/bash
# First-run check of a packaged Aethyros.app with nothing from this machine's profile:
# an empty home folder, empty preferences, no AETHYROS_* or AETHYROS_* variables and no PATH beyond the system's.
# CFFIXED_USER_HOME moves the home folder but not preferences (cfprefsd keeps the real ones), so the check runs a
# copy of the bundle under its own identifier; the copy's binaries are the signed ones, only the outer seal is redone.
# Opens the Aethyros section directly, waits for the engine, the embedded database and the task service to come up, then kills the app as a crash would and checks that no
# engine, service or database process is left behind.
#   Scripts/fresh-state-check.sh <Aethyros.app> [report-dir]
# The app window appears on screen while the check runs.
set -u
app=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
report=${2:-$(mktemp -d /tmp/aethyros-fresh-report.XXXX)}
mkdir -p "$report"
home=$(mktemp -d /tmp/aethyros-fresh.XXXX)
mkdir -p "$home/tmp"
pass=0; fail=0
check() { if eval "$2"; then echo "PASS  $1"; pass=$((pass + 1)); else echo "FAIL  $1"; fail=$((fail + 1)); fi; }

codesign --verify --deep --strict "$app" 2>"$report/codesign.txt"
check "signature verifies (deep, strict)" '[[ $? == 0 ]]'
codesign -dv --verbose=2 "$app" >>"$report/codesign.txt" 2>&1
check "hardened runtime on the app" 'grep -q "flags=.*runtime" "$report/codesign.txt"'
check "no fixture or QA mode compiled in" '! strings "$app/Contents/MacOS/Aethyros" | grep -q AETHYROS_QA_SCENE'
check "bundle carries its own Python runtime" '[[ -x "$app/Contents/Resources/python/bin/python3.12" ]]'

copy="$home/Aethyros Fresh.app"
ditto "$app" "$copy"
/usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier com.aethyros.app.fresh$$" "$copy/Contents/Info.plist"
codesign --force --options runtime --entitlements "$(dirname "$0")/aethyros.entitlements" --sign - "$copy" 2>/dev/null
check "fresh copy (own identifier, empty preferences) verifies" 'codesign --verify --deep --strict "$copy" 2>/dev/null && [[ -z $(defaults read com.aethyros.app.fresh$$ 2>/dev/null) ]]'
app_under_test="$copy"

started=$(date +%s)
env -i HOME="$home" CFFIXED_USER_HOME="$home" TMPDIR="$home/tmp/" USER="$USER" LOGNAME="$USER" \
  PATH=/usr/bin:/bin:/usr/sbin:/sbin LANG=en_US.UTF-8 \
  "$app_under_test/Contents/MacOS/Aethyros" -aethyros.section Aethyros -aethyros.restoreLastSession NO >"$report/app.log" 2>&1 &
pid=$!
service="$home/Library/Logs/Aethyros/service.log"
for _ in $(seq 1 180); do
  grep -q "Application startup complete" "$service" 2>/dev/null && break
  kill -0 $pid 2>/dev/null || break
  sleep 0.5
done
ready=$(( $(date +%s) - started ))
# The app's first health probe is logged a moment after start-up completes.
for _ in $(seq 1 20); do grep -q '"route": "/health", "status": 200' "$service" 2>/dev/null && break; sleep 0.5; done
check "app still running" 'kill -0 $pid 2>/dev/null'
check "engine started" 'grep -q "\"type\":\"ready\"" "$home/Library/Logs/Aethyros/engine.log"'
check "embedded database created in ~/.aethyros" '[[ -f "$home/.aethyros/postgres/PG_VERSION" ]]'
check "task service started from the bundle in ${ready}s" 'grep -q "Application startup complete" "$service" 2>/dev/null'
check "service answers health checks" 'grep -q "\"route\": \"/health\", \"status\": 200" "$service" 2>/dev/null'
check "Aethyros workspace folder created" '[[ -d "$home/.aethyros/workspace" ]]'
check "nothing written into the running bundle" 'codesign --verify --deep --strict "$app_under_test" 2>/dev/null'
sleep 3
ps -axo pid,ppid,command | grep -F "$home" | grep -v grep >"$report/processes-before.txt"
cp "$service" "$report/service.log" 2>/dev/null
cp "$home/Library/Logs/Aethyros/engine.log" "$report/engine.log" 2>/dev/null

kill -KILL $pid
sleep 6
ps -axo pid,ppid,command | grep -F "$home" | grep -v grep >"$report/processes-after.txt"
check "no process left after the app is killed" '[[ ! -s "$report/processes-after.txt" ]]'
check "database stopped (no postmaster.pid)" '[[ ! -f "$home/.aethyros/postgres/postmaster.pid" ]]'

defaults delete com.aethyros.app.fresh$$ >/dev/null 2>&1
rm -rf "$copy"
echo "passed $pass, failed $fail; report: $report; home: $home"
[[ $fail == 0 ]]
