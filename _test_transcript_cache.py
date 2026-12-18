#!/usr/bin/env python3.11
"""Behavioural tests for resolve_transcript_genes() failure handling.

Offline — every Ensembl call is faked. Run from the repo root:

    PYTHONIOENCODING=utf-8 python3.11 _test_transcript_cache.py

Why this file exists
--------------------
The cache used to record a failed REST batch as `None` for every id in it,
with the comment "so we don't re-try every run". Because the resolver only
looks up ids that are absent (`if m not in cache`), that made a single
transient Ensembl outage a PERMANENT blank gene for those transcripts, and
nothing in the build output said so. "Could not be retrieved" was stored as
"does not exist".

These tests pin the distinction:
  T1  request failed          -> cache nothing, warn, let the next run retry
  T2  Ensembl says "no such id" -> cache None (authoritative, stop asking)
  T3  one blip then success   -> retry recovers, provenance stored
"""
import importlib.util
import io
import json
import pathlib
import sys
import tempfile
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent


def load_module():
    src = HERE / 'integrate_data.py'
    spec = importlib.util.spec_from_file_location('idata_under_test', src)
    mod = importlib.util.module_from_spec(spec)
    sys.modules['idata_under_test'] = mod
    spec.loader.exec_module(mod)
    return mod


class FakeResp:
    def __init__(self, payload):
        self._p = json.dumps(payload).encode('utf-8')

    def read(self):
        return self._p

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def make_fixture(mod):
    tmp = pathlib.Path(tempfile.mkdtemp())
    mod.TRANSCRIPT_CACHE_FILE = tmp / 'tc.json'
    ex = tmp / 'extracted'
    ex.mkdir()
    (ex / 'TEST_final_enhanced.txt').write_text(
        'gene_symbol\tsource\n'
        '\tENST00000111111.1_1_1:1-2:+|nuORF\n'
        '\tENST00000222222.2_1_1:3-4:+|nuORF\n',
        encoding='utf-8')
    return ex


def run(mod, ex, opener):
    urllib.request.urlopen = opener
    if mod.TRANSCRIPT_CACHE_FILE.exists():
        mod.TRANSCRIPT_CACHE_FILE.unlink()
    buf, old = io.StringIO(), sys.stdout
    sys.stdout = buf
    try:
        cache = mod.resolve_transcript_genes(ex)
    finally:
        sys.stdout = old
    return cache, buf.getvalue()


def main():
    mod = load_module()
    ex = make_fixture(mod)
    real_open, real_sleep = urllib.request.urlopen, mod.time.sleep
    mod.time.sleep = lambda s: None  # skip the backoff wait
    failures = []

    try:
        # ---- T1: total outage must cache NOTHING -------------------------
        calls = {'n': 0}

        def always_fail(req, timeout=None):
            calls['n'] += 1
            raise OSError('simulated 503 from Ensembl')

        cache, log = run(mod, ex, always_fail)
        if cache != {}:
            failures.append('T1: a failed request cached %r (expected nothing, so the '
                            'next run retries)' % (cache,))
        if calls['n'] != 3:
            failures.append('T1: made %d attempt(s), expected 3 retries' % calls['n'])
        if 'UNRESOLVED' not in log:
            failures.append('T1: build log does not report the unresolved ids')
        persisted = (json.loads(mod.TRANSCRIPT_CACHE_FILE.read_text())
                     if mod.TRANSCRIPT_CACHE_FILE.exists() else {})
        if persisted:
            failures.append('T1: persisted %r after an outage' % (persisted,))
        print('T1 total outage          : %s' % ('FAIL' if failures else 'pass'))

        # ---- T2: authoritative absence IS cached --------------------------
        before = len(failures)

        def unknown(req, timeout=None):
            return FakeResp({'ENST00000111111': None, 'ENST00000222222': None})

        cache, log = run(mod, ex, unknown)
        if cache != {'ENST00000111111': None, 'ENST00000222222': None}:
            failures.append('T2: authoritative absence not recorded: %r' % (cache,))
        print('T2 Ensembl "no such id"  : %s' % ('FAIL' if len(failures) > before else 'pass'))

        # ---- T3: a blip recovers, provenance is stored --------------------
        before = len(failures)
        state = {'n': 0}

        def blip(req, timeout=None):
            state['n'] += 1
            if state['n'] == 1:
                raise OSError('simulated timeout')
            return FakeResp({
                'ENST00000111111': {
                    'display_name': 'TNS4-201', 'Parent': 'ENSG00000055208',
                    'biotype': 'protein_coding', 'seq_region_name': '17',
                    'start': 100, 'end': 200, 'strand': 1,
                    'version': 10, 'assembly_name': 'GRCh38'},
                'ENST00000222222': None})

        cache, log = run(mod, ex, blip)
        got = cache.get('ENST00000111111') or {}
        if got.get('gene_symbol') != 'TNS4':
            failures.append('T3: retry did not recover the record: %r' % (got,))
        if got.get('version') != 10 or got.get('assembly') != 'GRCh38':
            failures.append('T3: version/assembly provenance missing: %r' % (got,))
        if cache.get('ENST00000222222', 'MISSING') is not None:
            failures.append('T3: authoritative absence lost alongside a success')
        print('T3 blip then success     : %s' % ('FAIL' if len(failures) > before else 'pass'))
    finally:
        urllib.request.urlopen = real_open
        mod.time.sleep = real_sleep

    print()
    if failures:
        for f in failures:
            print('FAILED %s' % f)
        print('\n%d failure(s)' % len(failures))
        return 1
    print('all 3 transcript-cache behavioural tests passed')
    return 0


if __name__ == '__main__':
    sys.exit(main())
