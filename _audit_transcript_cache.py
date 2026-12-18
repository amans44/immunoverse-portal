#!/usr/bin/env python3.11
"""Audit ~/.cache/immunoverse/transcript_genes.json against live Ensembl.

    PYTHONIOENCODING=utf-8 python3.11 _audit_transcript_cache.py [--out report.md]

Read-only: it never writes the cache and never touches data_js/.

What it answers
---------------
The cache is append-only (an entry already present is never re-validated), so
its coordinates track the annotation the dataset pins rather than the current
Ensembl release. Before "refreshing" anything, you have to know which of three
very different things you are looking at:

  * annotation lag  - the source data pins transcript version N, Ensembl has
                      moved to N+1 and the coordinates moved with it. The
                      cached value is CORRECT for the data it describes.
                      Refreshing these makes the portal disagree with its own
                      source strings.
  * true staleness  - same transcript version, different coordinates. That is
                      a wrong cache entry and worth fixing.
  * absent          - Ensembl has no record for the id in the current release.

Verdict as of 2026-12-18 (Ensembl 116): 203 coordinate disagreements, of which
177 are provably annotation lag and 0 are true staleness (26 could not be
classified because the source strings carry no version for them); 4 entries
carry gene symbols Ensembl has since renamed; all 78 nulls are ids genuinely
unknown to Ensembl 116, not outage casualties.
"""
import argparse
import csv
import glob
import io
import json
import os
import re
import sys
import time
import urllib.request
from collections import Counter

CACHE = os.path.expanduser('~/.cache/immunoverse/transcript_genes.json')
EXTRACTED = os.path.expanduser('~/.cache/immunoverse/extracted')
ENDPOINT = 'https://rest.ensembl.org/lookup/id?expand=0'


def post(ids, label=''):
    """Batch POST, mirroring what integrate_data.py does."""
    out = {}
    for start in range(0, len(ids), 1000):
        chunk = ids[start:start + 1000]
        req = urllib.request.Request(
            ENDPOINT, data=json.dumps({'ids': chunk}).encode('utf-8'),
            headers={'Content-Type': 'application/json', 'Accept': 'application/json'},
            method='POST')
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    out.update(json.loads(resp.read().decode('utf-8')))
                break
            except Exception as e:
                print('  [warn] %s batch %d retry %d: %s' % (label, start, attempt, e))
                time.sleep(5)
        print('  %s fetched %d/%d' % (label, len(out), len(ids)))
    return out


def pinned_versions(wanted):
    """Highest transcript version each id is pinned to in the source tables."""
    out = {}
    files = sorted(glob.glob(os.path.join(EXTRACTED, '*_final_enhanced.txt')))
    print('  scanning %d extracted table(s) for versioned ENSTs...' % len(files))
    for fn in files:
        with io.open(fn, encoding='utf-8', errors='replace') as f:
            for row in csv.DictReader(f, delimiter='\t'):
                src = row.get('source') or ''
                if 'ENST' not in src:
                    continue
                for enst, ver in re.findall(r'(ENST\d+)\.(\d+)', src):
                    if enst in wanted:
                        out[enst] = max(out.get(enst, 0), int(ver))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', help='write a markdown report here')
    args = ap.parse_args()

    if not os.path.exists(CACHE):
        print('no cache at %s' % CACHE)
        return 1
    cache = json.load(io.open(CACHE, encoding='utf-8'))
    resolved = [k for k, v in cache.items() if v and v.get('ensg')]
    nulls = [k for k, v in cache.items() if not v]
    print('cache: %d entries (%d resolved, %d null)' % (len(cache), len(resolved), len(nulls)))

    live = post(resolved, 'resolved')
    suspect = [t for t in resolved
               if not live.get(t)
               or cache[t].get('start') != live[t].get('start')
               or cache[t].get('end') != live[t].get('end')
               or (cache[t].get('display_name') or '') != (live[t].get('display_name') or '')]
    coord = [t for t in suspect if live.get(t) and (
        cache[t].get('start') != live[t].get('start') or cache[t].get('end') != live[t].get('end'))]
    name_only = [t for t in suspect if t not in coord and live.get(t)]
    gone = [t for t in suspect if not live.get(t)]

    pins = pinned_versions(set(coord))
    verdict, rows = Counter(), []
    for t in coord:
        c, l = cache[t], live[t]
        pv, lv = pins.get(t), l.get('version')
        if pv is None:
            k = 'unclassified_no_version_in_source'
        elif pv < lv:
            k = 'annotation_lag'
        elif pv == lv:
            k = 'TRUE_STALENESS'
        else:
            k = 'source_newer_than_ensembl'
        verdict[k] += 1
        rows.append((t, k, pv, lv,
                     (c.get('start') or 0) - (l.get('start') or 0),
                     (c.get('end') or 0) - (l.get('end') or 0),
                     l.get('display_name') or ''))

    live_nulls = post(nulls, 'nulls') if nulls else {}
    null_ok = [t for t in nulls if live_nulls.get(t)]

    print('\n=== VERDICT (Ensembl release %s) ===' % (
        next((v.get('assembly_name') for v in live.values() if v), '?')))
    print('  coordinate disagreements : %d' % len(coord))
    for k, v in verdict.most_common():
        print('      %-34s %d' % (k, v))
    print('  symbol renamed only      : %d' % len(name_only))
    print('  id unknown to Ensembl    : %d' % len(gone))
    print('  null entries             : %d (%d resolvable now = wrongly blanked, %d genuinely unknown)'
          % (len(nulls), len(null_ok), len(nulls) - len(null_ok)))
    if verdict.get('TRUE_STALENESS'):
        print('\n  [!] %d entry(ies) differ at the SAME transcript version -> genuinely wrong.'
              % verdict['TRUE_STALENESS'])
    else:
        print('\n  No entry differs at the same transcript version: nothing is provably wrong.')
    if null_ok:
        print('  [!] %d null entry(ies) resolve now -> they were blanked by a failed request.'
              % len(null_ok))

    if args.out:
        with io.open(args.out, 'w', encoding='utf-8') as f:
            f.write('# Transcript cache audit\n\n')
            f.write('cache: %d entries (%d resolved, %d null)\n\n' % (len(cache), len(resolved), len(nulls)))
            f.write('| verdict | count |\n|---|---|\n')
            for k, v in verdict.most_common():
                f.write('| %s | %d |\n' % (k, v))
            f.write('| symbol renamed only | %d |\n' % len(name_only))
            f.write('| id unknown to Ensembl | %d |\n' % len(gone))
            f.write('| nulls resolvable now | %d |\n' % len(null_ok))
            f.write('\n## Coordinate disagreements\n\n')
            f.write('| ENST | verdict | src ver | ensembl ver | dstart | dend | symbol |\n')
            f.write('|---|---|---|---|---|---|---|\n')
            for r in sorted(rows, key=lambda x: (x[1], x[0])):
                f.write('| %s | %s | %s | %s | %s | %s | %s |\n' % r)
            if name_only:
                f.write('\n## Renamed symbols\n\n')
                for t in name_only:
                    f.write('- %s: cache %r -> Ensembl %r\n' % (
                        t, cache[t].get('display_name'), live[t].get('display_name')))
        print('\nreport: %s' % args.out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
