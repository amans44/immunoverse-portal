#!/usr/bin/env bash
#
# Refresh the Cloudflare R2 backup mirror from the NYU public asset share.
#
# Run this after Frank uploads a new batch of figures to NYU. It is INCREMENTAL:
# it lists NYU, lists R2, and transfers only the difference — so a routine top-up
# moves a few MB, not the full 7.5 GB.
#
# NYU is and remains the PRIMARY source. R2 is a byte-identical backup that the
# portal only reads when NYU does not respond (see ARCHITECTURE.md, "Secondary
# figure source"). Never upload figures straight to R2: they would exist only in
# the backup and so be invisible except during an NYU outage.
#
# Usage:
#   export R2_ACCOUNT_ID=d50100b70c1dac18162044694f4da4c9
#   export AWS_ACCESS_KEY_ID=...        # R2 API token, scoped to this bucket
#   export AWS_SECRET_ACCESS_KEY=...    # delete the token again when finished
#   bash scripts/resync_r2_mirror.sh
#
#   --dry-run     report what WOULD transfer, change nothing (needs credentials,
#                 because it compares against the live R2 listing)
#   --list-only   list NYU and stop. Needs NO credentials — use it to check the
#                 file set and the filter before asking anyone for a token.
#
# TWO TREES ARE MIRRORED, and they are configured differently:
#
#   PNGs (the default)
#       bash scripts/resync_r2_mirror.sh
#       -> SUB=assets, a single flat directory, every file.
#
#   SVGs (percentile + spectrum only; added 2026-12-18)
#       SUB=assets_svg DIRS="AML NBL" KINDS='(_percentile\.svg|spectrum)' \
#         bash scripts/resync_r2_mirror.sh
#       -> assets_svg/ is nested one level per cohort, so DIRS names the
#          subdirectories to walk. KINDS filters by basename.
#       ⚠ rank_abundance is deliberately EXCLUDED: it is 4,240 files and
#          5.53 GB of the 6.75 GB tree, versus 1.22 GB for the 14,582
#          percentile+spectrum files the drawer actually inlines. If you ever
#          widen KINDS, widen the client-side allowlist in index.html
#          (_ivMirrorSvgUrl) to match, or the extra files will sit in the
#          bucket unreachable.
#
# ⚠ SVGs ALSO NEED A BUCKET CORS POLICY. PNGs reach the page through <img>,
#   which needs no CORS; SVGs are inlined with fetch(), which does. As of
#   2026-12-18 the bucket has NO CORS policy (OPTIONS preflight -> 403), so
#   mirrored SVGs are uploadable but NOT yet readable by the portal. See
#   scripts/r2_cors.json and ARCHITECTURE.md "Secondary figure source".
#
# Requires: curl (>=7.66 for -Z) and the aws CLI. R2 is S3-compatible, so the
# aws CLI is only acting as an S3 client — no AWS account is involved.
set -uo pipefail

BASE="${BASE:-https://genome.med.nyu.edu/public/yarmarkovichlab/ImmunoVerse}"
SUB="${SUB:-assets}"
DIRS="${DIRS:-}"                 # subdirectories to walk; empty = flat tree
KINDS="${KINDS:-}"               # ERE a basename must match; empty = all files
BUCKET="${BUCKET:-immunoverse}"
PAR="${PAR:-12}"                 # parallel transfers; keep modest, NYU is someone else's server

MODE=run
case "${1:-}" in
  --dry-run)   MODE=dry ;;
  --list-only) MODE=list ;;
  '')          ;;
  *)           echo "unknown argument: $1" >&2; exit 2 ;;
esac

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
log(){ printf '[%s] %s\n' "$(date +%H:%M:%S)" "$*"; }

# ---- 1. what NYU has -------------------------------------------------------
# One listing per directory. Names are stored RELATIVE TO $SUB, so a nested
# tree yields "AML/PEP_percentile.svg" and the flat tree yields "PEP.png" —
# which keeps the diff, the download and the upload identical for both.
: > "$WORK/nyu.txt"
if [ -z "$DIRS" ]; then
  log "listing NYU $SUB/ ..."
  curl -sS --max-time 900 "$BASE/$SUB/" -o "$WORK/listing.html" \
    || { log "ERROR: cannot reach NYU"; exit 1; }
  grep -oE 'href="[^"?][^"]*\.(png|svg)"' "$WORK/listing.html" \
    | sed 's/href="//;s/"//' | grep -v '^\./' | sort -u >> "$WORK/nyu.txt"
else
  for d in $DIRS; do
    log "listing NYU $SUB/$d/ ..."
    curl -sS --max-time 900 "$BASE/$SUB/$d/" -o "$WORK/listing.html" \
      || { log "ERROR: cannot reach NYU ($d)"; exit 1; }
    grep -oE 'href="[^"?][^"]*\.(png|svg)"' "$WORK/listing.html" \
      | sed 's/href="//;s/"//' | grep -v '^\./' | sed "s#^#$d/#" >> "$WORK/nyu.txt"
  done
  sort -u -o "$WORK/nyu.txt" "$WORK/nyu.txt"
fi
log "  NYU: $(wc -l < "$WORK/nyu.txt") files"

if [ -n "$KINDS" ]; then
  BEFORE=$(wc -l < "$WORK/nyu.txt")
  grep -E "$KINDS" "$WORK/nyu.txt" > "$WORK/filtered.txt" || true
  mv "$WORK/filtered.txt" "$WORK/nyu.txt"
  log "  filter '$KINDS': $(wc -l < "$WORK/nyu.txt") of $BEFORE files selected"
fi

if [ "$(wc -l < "$WORK/nyu.txt")" -eq 0 ]; then
  log "ERROR: nothing selected — check SUB/DIRS/KINDS before going further"; exit 1
fi

if [ "$MODE" = list ]; then
  log "--list-only: stopping before any R2 access. Sample:"
  head -5 "$WORK/nyu.txt" | sed 's/^/    /'
  log "    ... and $(( $(wc -l < "$WORK/nyu.txt") - 5 )) more"
  exit 0
fi

ENDPOINT="https://${R2_ACCOUNT_ID:?set R2_ACCOUNT_ID (or use --list-only)}.r2.cloudflarestorage.com"

# ---- 2. what R2 already has ------------------------------------------------
log "listing R2 s3://$BUCKET/$SUB/ ... (slow on ~200k objects)"
aws s3 ls "s3://$BUCKET/$SUB/" --endpoint-url "$ENDPOINT" --recursive \
  | awk '{ $1=""; $2=""; $3=""; sub(/^ +/,""); print }' \
  | sed "s#^$SUB/##" | sort -u > "$WORK/r2.txt"
log "  R2 : $(wc -l < "$WORK/r2.txt") objects"

# ---- 3. the difference -----------------------------------------------------
comm -23 "$WORK/nyu.txt" "$WORK/r2.txt" > "$WORK/new.txt"
comm -13 "$WORK/nyu.txt" "$WORK/r2.txt" > "$WORK/stale.txt"
NEW=$(wc -l < "$WORK/new.txt"); STALE=$(wc -l < "$WORK/stale.txt")
log "  NEW on NYU, missing from R2 : $NEW"
log "  in R2 but not in this selection : $STALE  (left alone; with a KINDS filter this is expected — it counts everything the filter excluded)"

if [ "$NEW" -eq 0 ]; then log "mirror already current — nothing to do"; exit 0; fi
if [ "$MODE" = dry ]; then log "--dry-run: stopping here"; head -20 "$WORK/new.txt" | sed 's/^/    /'; exit 0; fi

# ---- 4. fetch just the new files -------------------------------------------
# curl's own parallel mode via a config file. Do NOT use `export -f` + xargs
# here: the function does not survive into the subshells on Git-Bash/mingw and
# it silently fetches empty URLs.
mkdir -p "$WORK/dl"
for d in $DIRS; do mkdir -p "$WORK/dl/$d"; done
: > "$WORK/curl.conf"
while IFS= read -r f; do
  [ -z "$f" ] && continue
  printf 'url = "%s/%s/%s"\noutput = "%s/dl/%s"\n' "$BASE" "$SUB" "$f" "$WORK" "$f" >> "$WORK/curl.conf"
done < "$WORK/new.txt"
log "downloading $NEW new files ..."
curl -sS -Z --parallel-max "$PAR" --fail --retry 3 --retry-delay 2 \
     --max-time 120 --connect-timeout 20 -K "$WORK/curl.conf" || true
GOT=$(find "$WORK/dl" -type f -size +0c | wc -l)
log "  downloaded $GOT / $NEW"

# A short download is NYU rate-limiting or dropping connections, not a reason to
# stop: the sync is incremental, so re-running picks up whatever is still missing.
if [ "$GOT" -lt "$NEW" ]; then
  log "  [warn] $(( NEW - GOT )) file(s) did not download. Re-run to pick them up."
fi
if [ "$GOT" -eq 0 ]; then log "ERROR: nothing downloaded — not touching R2"; exit 1; fi

# ---- 5. push to R2 ---------------------------------------------------------
log "uploading to R2 ..."
aws s3 sync "$WORK/dl" "s3://$BUCKET/$SUB" --endpoint-url "$ENDPOINT" \
    --no-progress --only-show-errors
log "DONE — mirror refreshed with $GOT file(s)"
log "Remember to delete the R2 API token now that the sync is finished."
