"""
Integrate all ImmunoVerse data from Dropbox into the portal's data_js/ files.

Data sources (live from the shared Dropbox folder — downloaded automatically):
  - {CANCER}_final_enhanced.txt  — per-cancer peptide tables with full annotations
  - {CANCER}_metadata.txt        — per-sample HLA types for computing recurrency
  - final_immunogenicity.txt     — two-model immunogenicity table (DeepImmuno +
                                   PRIME %rank) per peptide-HLA pair; primary source
  - all_deepimmuno_immunogenicity.txt — DeepImmuno-only predictions; the legacy
                                   fallback used when the combined table is absent
  - US_HLA_frequency.csv         — US population HLA CARRIER (phenotype)
                                   frequencies, not allele frequencies. NOTE: this
                                   script downloads it but never parses it; the
                                   portal carries a frozen hand-pasted copy in
                                   index.html, so upstream fixes do not propagate.

On every run this script checks the local cache (default: ~24h). If the cache is
missing or stale, it re-downloads the Dropbox folder as a ZIP and extracts it.
Point IMMUNOVERSE_DROPBOX_URL at a different share to swap data sources.
"""

import ast
import csv
import io
import json
import os
import re
import shutil
import statistics
import sys
import time
import urllib.request
import zipfile
from collections import defaultdict, Counter
from pathlib import Path

# === CONFIGURATION ===
# Note: GitHub Actions resolves an unset `vars.X` to an empty string, not to
# an unset env var — so use `or` instead of `os.environ.get(..., default)` to
# fall through to the hardcoded share URL when the env var is empty.
DROPBOX_URL = os.environ.get('IMMUNOVERSE_DROPBOX_URL', '').strip() or \
    'https://www.dropbox.com/scl/fo/qj3k8bjgg1ipcmm80ecea/AFZhbNO5cpsdrcUeJdJRu1E?rlkey=fm65q8x6h8vg6h5zlyvixt4f2&dl=1'
# Where the extracted Dropbox files are cached between runs.
EXTRACTED_DIR = Path(os.environ.get('IMMUNOVERSE_DATA', Path.home() / '.cache' / 'immunoverse' / 'extracted'))
CACHE_ZIP = EXTRACTED_DIR.parent / 'dropbox.zip'
CACHE_TTL_SECONDS = int(os.environ.get('IMMUNOVERSE_CACHE_TTL', 60 * 60 * 24))  # 24h default
FORCE_REFRESH = os.environ.get('IMMUNOVERSE_FORCE_REFRESH', '0') == '1'
OUT_DIR = Path(os.path.dirname(os.path.abspath(__file__))) / 'data_js'


def ensure_raw_data():
    """Download+extract Dropbox folder if local cache is missing or stale.

    Honors IMMUNOVERSE_DATA for pre-extracted local runs (skip download if
    the folder already contains the expected index file)."""
    sentinel = EXTRACTED_DIR / 'all_deepimmuno_immunogenicity.txt'
    fresh = sentinel.exists() and (time.time() - sentinel.stat().st_mtime) < CACHE_TTL_SECONDS
    if fresh and not FORCE_REFRESH:
        age_h = (time.time() - sentinel.stat().st_mtime) / 3600
        print(f'Using cached Dropbox data at {EXTRACTED_DIR} ({age_h:.1f}h old)')
        return

    EXTRACTED_DIR.parent.mkdir(parents=True, exist_ok=True)
    print(f'Downloading Dropbox folder -> {CACHE_ZIP}')
    url = DROPBOX_URL
    # Force dl=1 so we get the zip instead of the HTML viewer page.
    if 'dl=0' in url:
        url = url.replace('dl=0', 'dl=1')
    elif 'dl=1' not in url:
        sep = '&' if '?' in url else '?'
        url = f'{url}{sep}dl=1'

    req = urllib.request.Request(url, headers={'User-Agent': 'ImmunoVerse-Portal/1.0'})
    with urllib.request.urlopen(req, timeout=600) as resp, open(CACHE_ZIP, 'wb') as f:
        shutil.copyfileobj(resp, f)

    if EXTRACTED_DIR.exists():
        shutil.rmtree(EXTRACTED_DIR)
    EXTRACTED_DIR.mkdir(parents=True, exist_ok=True)

    print(f'Extracting -> {EXTRACTED_DIR}')
    with zipfile.ZipFile(CACHE_ZIP) as zf:
        for member in zf.namelist():
            # Flatten structure and drop absolute paths Dropbox sometimes injects.
            name = os.path.basename(member)
            if not name:
                continue
            with zf.open(member) as src, open(EXTRACTED_DIR / name, 'wb') as dst:
                shutil.copyfileobj(src, dst)
    # Touch sentinel so TTL kicks in.
    sentinel.touch(exist_ok=True)
    print(f'Downloaded and extracted {sum(1 for _ in EXTRACTED_DIR.iterdir())} files.')

CANCER_META = {
    'AML':  ('Acute Myeloid Leukemia',           'Heme'),
    'BLCA': ('Bladder Urothelial Carcinoma',      'GU'),
    'BRCA': ('Breast Invasive Carcinoma',         'Breast'),
    'CESC': ('Cervical Squamous Cell Carcinoma',  'Gyn'),
    'CHOL': ('Cholangiocarcinoma',                'GI'),
    'COAD': ('Colon Adenocarcinoma',              'GI'),
    'DLBC': ('Diffuse Large B-cell Lymphoma',     'Heme'),
    'ESCA': ('Esophageal Carcinoma',              'GI'),
    'GBM':  ('Glioblastoma Multiforme',           'CNS'),
    'HNSC': ('Head & Neck Squamous Cell Carc.',   'H&N'),
    'KIRC': ('Kidney Renal Clear Cell Carc.',     'GU'),
    'LIHC': ('Liver Hepatocellular Carcinoma',    'GI'),
    'LUAD': ('Lung Adenocarcinoma',               'Lung'),
    'LUSC': ('Lung Squamous Cell Carcinoma',      'Lung'),
    'MESO': ('Mesothelioma',                      'Thoracic'),
    'NBL':  ('Neuroblastoma',                     'Pediatric'),
    'OV':   ('Ovarian Serous Cystadenocarc.',     'Gyn'),
    'PAAD': ('Pancreatic Adenocarcinoma',         'GI'),
    'RT':   ('Rhabdoid Tumor',                    'Pediatric'),
    'SKCM': ('Skin Cutaneous Melanoma',           'Skin'),
    'STAD': ('Stomach Adenocarcinoma',            'GI'),
}

CLASS_LABELS = {
    # Must mirror CLASS_LABELS in index.html — this dict builds the search index's
    # class metadata, so a name that differs here is a name search cannot find.
    # Names follow Figure 1B of the manuscript; brackets carry the prior wording.
    'self_gene': 'Self-gene (Canonical self-antigen)',
    'splicing': 'Splicing (Alternative splicing)',
    'variant': 'Variant (Mutation neoantigen)',
    'nuORF': 'Cryptic ORF (nuORF)',
    'lncRNA': 'lncRNA',
    'pseudogene': 'Pseudogene',
    'ERV': 'TE Autonomous (Endogenous retroelement)',
    'TE_chimeric_transcript': 'TE Chimera (TE chimeric transcript)',
    'intron_retention': 'Intron retention',
    'fusion': 'Fusion (Gene fusion)',
    'pathogen': 'Pathogen (Microbial / viral)',
    'rna_edit': 'RNA editing',
    'circRNA': 'Circular RNA',
}


TRANSCRIPT_CACHE_FILE = EXTRACTED_DIR.parent / 'transcript_genes.json'


def resolve_transcript_genes(extracted_dir):
    """Collect unique ENSTs from rows missing gene_symbol, then batch-lookup
    their parent gene via Ensembl REST. Cached on disk between runs so we
    only ever hit the API for new transcripts.

    This rescues nuORF, splicing, and ERV rows where the raw tables only
    carry a transcript ID (e.g. "ENST00000254051.10_1_17:..._|nuORF" ->
    resolves to TNS4). Failures are tolerated — the UI falls back to
    "unknown gene".

    Two outcomes that look alike in the data are kept apart on purpose:
      * Ensembl answered and has no record for the id -> cached as None.
        Authoritative, so we stop asking.
      * The request failed -> NOT cached, so the next run retries, and the
        build log says so. Never collapse these two; a cached failure is
        indistinguishable from "this transcript does not exist".

    Note the cache is otherwise append-only: an entry already present is never
    re-validated, so coordinates age with the annotation the dataset pins
    rather than tracking the current Ensembl release. See ARCHITECTURE.md
    "Transcript-gene cache" before changing that."""
    import json as _json
    cache = {}
    if TRANSCRIPT_CACHE_FILE.exists():
        try:
            cache = _json.loads(TRANSCRIPT_CACHE_FILE.read_text())
        except Exception:
            cache = {}

    wanted = set()
    for fn in extracted_dir.glob('*_final_enhanced.txt'):
        with open(fn, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f, delimiter='\t')
            for r in reader:
                g = (r.get('gene_symbol') or '').strip()
                if g and g not in ('nan', 'None'):
                    continue
                src = r.get('source') or ''
                for m in re.findall(r'ENST\d+', src):
                    if m not in cache:
                        wanted.add(m)
    if not wanted:
        print(f'  Transcript-gene cache: {len(cache)} resolved (no new lookups needed)')
        return cache

    print(f'  Transcript-gene cache: resolving {len(wanted)} new ENSTs from Ensembl REST...')
    ids = list(wanted)
    batch_size = 1000
    failed_batches = 0   # request never succeeded -> ids deliberately left uncached
    failed_ids = 0
    unknown_ids = 0      # Ensembl answered "no such id" -> cached as None on purpose
    for start in range(0, len(ids), batch_size):
        chunk = ids[start:start + batch_size]
        payload = _json.dumps({'ids': chunk}).encode('utf-8')
        req = urllib.request.Request(
            'https://rest.ensembl.org/lookup/id?expand=0',
            data=payload,
            headers={'Content-Type': 'application/json', 'Accept': 'application/json'},
            method='POST',
        )
        # Retry a blip before giving up: a transient 5xx/timeout must never be
        # mistaken for an answer about these transcripts.
        data = None
        last_err = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    data = _json.loads(resp.read().decode('utf-8'))
                break
            except Exception as e:
                last_err = e
                if attempt < 2:
                    time.sleep(5 * (attempt + 1))
        if data is None:
            # A failed REQUEST is not evidence about these transcripts, so do
            # NOT write None for them: leaving them absent means the next run
            # retries them. The previous code cached the whole batch as None
            # "so we don't re-try every run", which turned a single Ensembl
            # outage into a permanently blank gene for every transcript in the
            # batch, with nothing in the output to show why. Do not reintroduce.
            failed_batches += 1
            failed_ids += len(chunk)
            print(f'  [warn] Ensembl REST batch {start}-{start+len(chunk)} failed '
                  f'after 3 attempts: {last_err}')
            print(f'  [warn]   -> {len(chunk)} transcript(s) left UNRESOLVED (not cached); '
                  f'the next run will retry them.')
            continue
        for enst, info in data.items():
            if not info:
                # Ensembl answered and has no record for this id in the current
                # release (retired//unknown). That answer is authoritative, so
                # caching None is correct here and saves a pointless re-ask.
                unknown_ids += 1
                cache[enst] = None
                continue
            cache[enst] = {
                'gene_symbol': (info.get('display_name') or '').split('-')[0],  # TNS4-201 -> TNS4
                'ensg': info.get('Parent') or '',
                'biotype': info.get('biotype') or '',
                # GRCh38 coordinates — needed to build the robust
                # useast.ensembl.org Gene/Summary URL with r= param.
                'chrom': info.get('seq_region_name') or '',
                'start': info.get('start') or 0,
                'end': info.get('end') or 0,
                'strand': info.get('strand') or 0,
                'display_name': info.get('display_name') or '',
                # Provenance, so a later audit can tell an annotation-version
                # difference from a genuinely wrong entry without having to
                # re-derive versions from the source strings. Entries written
                # before 2026-12-18 have neither field.
                'version': info.get('version') or 0,
                'assembly': info.get('assembly_name') or '',
            }
    try:
        TRANSCRIPT_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        TRANSCRIPT_CACHE_FILE.write_text(_json.dumps(cache))
    except Exception as e:
        print(f'  [warn] Could not persist transcript cache: {e}')
    resolved = sum(1 for v in cache.values() if v and v.get('gene_symbol'))
    nulls = sum(1 for v in cache.values() if not v)
    print(f'  Transcript-gene cache: {resolved}/{len(cache)} resolved total '
          f'({nulls} known to Ensembl as absent)')
    if unknown_ids:
        print(f'  Transcript-gene cache: {unknown_ids} id(s) this run have no record '
              f'in the current Ensembl release (cached as absent).')
    if failed_batches:
        print(f'  [warn] Transcript-gene cache: {failed_batches} batch(es) / {failed_ids} id(s) '
              f'could not be reached this run and were left uncached on purpose.')
        print(f'  [warn]   Those rows fall back to "unknown gene" until a later run '
              f'resolves them. This is a retrieval failure, not an absence of annotation.')
    return cache


def safe_float(v):
    if v is None or v == '' or v == 'nan' or v == 'None':
        return None
    try:
        f = float(v)
        if f != f:  # NaN check
            return None
        return f
    except (ValueError, TypeError):
        return None


def safe_int(v):
    f = safe_float(v)
    return int(f) if f is not None else 0


def safe_eval(s):
    """Safely evaluate Python literal strings (dicts, lists, tuples)."""
    if not s or s == 'nan' or s == 'None' or s == '':
        return None
    try:
        return ast.literal_eval(s)
    except Exception:
        return None


def parse_detailed_intensity(raw):
    """Parse the `detailed_intensity` column into a list of per-sample values.

    The column holds ONE value per immunopeptidome raw file in which the peptide
    was detected, e.g. 15 values for a peptide seen in 15 .raw files. It is NOT
    the same length as the `samples` column, which lists *biological conditions*
    (verified across all 21 cancers: `detailed_intensity` is >= `samples` on
    every row, equal on 12,203 of 26,546 and longer on the other 14,343 — e.g.
    COAD SLMEQIPHL has 15 intensities from the 2 conditions
    "HCT 116 5AZA,HCT 116"). It is never empty.

    Returns a list of floats rounded to 4 dp, in file order.
    """
    parsed = safe_eval(raw)
    if not isinstance(parsed, (list, tuple)):
        return []
    out = []
    for val in parsed:
        f = safe_float(val)
        if f is not None:
            out.append(round(f, 4))
    return out


def median_intensity(values):
    """Median of the per-sample intensities — the portal's `abund` column.

    Frank's definition, uniform across the manuscript and his Dash app: the
    peptide's abundance is the MEDIAN of `detailed_intensity`, not the separate
    upstream `relative_abundance` column the portal used until 2026-12-23.
    The two are genuinely different numbers (relative_abundance is not the
    median, mean, min or max of detailed_intensity on any row but one out of
    26,546 — differences run up to 0.996), so this is not a rounding fix.
    """
    if not values:
        return None
    return round(statistics.median(values), 4)


def normalize_hla(allele):
    """Normalize HLA allele to standard format: A*01:01

    Handles three input shapes used across the raw files:
      - HLA-A*02:01    (final_enhanced presented_by_each_sample_hla)
      - HLA-A*0201     (DeepImmuno immunogenicity file — no colon)
      - HLA-A0201 / A0201 (metadata sometimes)
    """
    if not allele:
        return None
    a = str(allele).replace('HLA-', '').strip()
    # A*0201 -> A*02:01 (DeepImmuno format — critical: prior bug was dropping these)
    m = re.match(r'^([ABC])\*(\d{2})(\d{2,3})$', a)
    if m:
        a = f'{m.group(1)}*{m.group(2)}:{m.group(3)}'
    else:
        # A0101 -> A*01:01
        m = re.match(r'^([ABC])(\d{2})(\d{2,3})$', a)
        if m:
            a = f'{m.group(1)}*{m.group(2)}:{m.group(3)}'
    return a if '*' in a else None


# --- nuORF subtype -> its own aberration class -------------------------------
# The raw tables put every non-canonical ORF in one `typ` bucket ("nuORF") and
# record what kind it is in `nuorf_type`. Two of those subtypes are distinct
# enough biologically to deserve their own class in the portal: peptides
# translated from long non-coding RNAs and from pseudogenes. The rest (uORF,
# dORF, out-of-frame, overlap, "Other") stay under "Cryptic ORF (nuORF)".
#
# `nuorf_type` survives unchanged at row index 16, so the drawer still shows the
# precise subtype for every one of these rows, including the two split out.
NUORF_SUBTYPE_CLASS = {
    'lncrna': 'lncRNA',
    'pseudogene': 'pseudogene',
}


def refine_nuorf_class(cls, nuorf_type):
    """Reassign nuORF rows whose subtype earns its own class.

    Matching is case-folded and whitespace-trimmed because the raw column is
    human-entered ("lncRNA", "Pseudogene"). Anything unrecognised — including an
    empty subtype — stays 'nuORF', so a new subtype appearing upstream degrades
    into the existing bucket rather than inventing a class nothing renders.
    """
    if cls != 'nuORF':
        return cls
    return NUORF_SUBTYPE_CLASS.get((nuorf_type or '').strip().lower(), 'nuORF')


def load_immunogenicity(filepath):
    """Load all_deepimmuno_immunogenicity.txt into a lookup dict: {(peptide, hla): score}"""
    immuno = {}
    with open(filepath, 'r') as f:
        reader = csv.DictReader(f, delimiter='\t')
        for row in reader:
            pep = row.get('peptide', '').strip()
            hla_raw = row.get('HLA', '').strip()
            score = safe_float(row.get('immunogenicity'))
            if pep and hla_raw and score is not None:
                hla = normalize_hla(hla_raw)
                if hla:
                    immuno[(pep, hla)] = round(score, 4)
    print(f'  Loaded {len(immuno)} immunogenicity scores')
    return immuno


def load_dual_immunogenicity(combined_path, deep_path=None):
    """Load the two-model immunogenicity table into two separate lookups.

    `final_immunogenicity.txt` columns: pep, hla, length,
    deepimmuno_immunogenicity, PRIME_immunogenicity. Returns

        ({(pep, hla): deepimmuno}, {(pep, hla): prime_rank}, stats)

    keyed on the peptide sequence plus the *normalized* allele (A*02:01), so
    HLA-A*0201 and HLA-A*02:01 land on the same key. Each model keeps its own
    dict because their missingness is independent and has different causes:

      - DeepImmuno is absent for every peptide whose length is not 9 or 10
        (DeepImmuno-CNN only accepts 9/10-mers).
      - PRIME is absent for HLA-C*03:01 (not in the allele list of the model
        version that produced this file) and for 15-mers (over its length
        ceiling).

    Absent stays absent: a missing cell is stored as no key at all, never as 0.
    Zero is a legal score for either model and is preserved. A pair that shows
    up twice with *different* values for a model is dropped for that model and
    counted in `stats['conflicts']` — we never silently pick a winner.

    `deep_path` is the legacy DeepImmuno-only file; when the combined table is
    missing it is used on its own so an older Dropbox snapshot still fills the
    DeepImmuno column (PRIME then stays empty everywhere).
    """
    stats = {'rows': 0, 'deep': 0, 'prime': 0, 'conflicts': 0, 'bad_allele': 0}
    deep, prime = {}, {}

    if not combined_path or not Path(combined_path).exists():
        if deep_path and Path(deep_path).exists():
            print(f'  {Path(combined_path).name if combined_path else "combined table"} not found — '
                  f'falling back to DeepImmuno-only file (PRIME column stays empty)')
            deep = load_immunogenicity(deep_path)
            stats['deep'] = len(deep)
        return deep, prime, stats

    def put(store, key, value, label):
        if value is None:
            return
        prev = store.get(key)
        if prev is not None and abs(prev - value) > 1e-9:
            stats['conflicts'] += 1
            print(f'  CONFLICT {label} {key[0]} {key[1]}: {prev} vs {value} — dropping both')
            store.pop(key, None)
            return
        store[key] = value

    with open(combined_path, 'r') as f:
        for row in csv.DictReader(f, delimiter='\t'):
            stats['rows'] += 1
            pep = (row.get('pep') or '').strip()
            hla_raw = (row.get('hla') or '').strip()
            if not pep or not hla_raw:
                continue
            hla = normalize_hla(hla_raw)
            if not hla:
                stats['bad_allele'] += 1
                continue
            key = (pep, hla)
            # `safe_float` maps '', 'nan' and 'None' to None — and 0.0 to 0.0.
            d = safe_float(row.get('deepimmuno_immunogenicity'))
            p = safe_float(row.get('PRIME_immunogenicity'))
            put(deep, key, None if d is None else round(d, 4), 'DeepImmuno')
            put(prime, key, None if p is None else round(p, 3), 'PRIME')

    stats['deep'], stats['prime'] = len(deep), len(prime)
    print(f'  Loaded {stats["rows"]:,} peptide-HLA rows: '
          f'{stats["deep"]:,} DeepImmuno, {stats["prime"]:,} PRIME %rank'
          + (f', {stats["conflicts"]} conflicts dropped' if stats['conflicts'] else '')
          + (f', {stats["bad_allele"]} unparseable alleles' if stats['bad_allele'] else ''))
    return deep, prime, stats


def is_phase2_row(row):
    """True when a metadata row belongs to the not-yet-searched phase-2 cohort.

    `{CANCER}_metadata.txt` lists HLA types for *every* sample on the shared
    drive, including the phase-2 batches whose peptides have **not** been
    searched yet — those carry a `phase2_` prefix on the `study` column and
    appear nowhere in `{CANCER}_final_enhanced.txt` (verified: zero `phase2_`
    occurrences in any enhanced table). Counting them would inflate every
    denominator against a numerator that can never grow to match. See
    ARCHITECTURE.md "HLA detection frequency denominators".

    The prefix only ever lands on `study` in the current files, but the other
    identity columns are checked too so a relabelled batch can't slip through.
    """
    for key in ('study', 'batch', 'sample', 'biology'):
        if str(row.get(key) or '').strip().startswith('phase2_'):
            return True
    return False


def is_excluded_row(row):
    """True when a metadata row was dropped from the upstream search.

    `{CANCER}_metadata.txt` carries a `special_note` column, and upstream marks
    deliberately-dropped runs with the literal value `excluded` (TMT runs and
    FAIMS duplicates, going by the sample names). Like `phase2_` rows these
    never appear in `{CANCER}_final_enhanced.txt`, so counting them inflates a
    denominator whose numerator can never grow to match.

    Missing this column was the whole COAD/KIRC discrepancy (2026-12-24). With
    only the phase-2 filter, COAD's cohort came out as 35 and KIRC's as 18,
    and `round(len(samples)/N, 2)` then disagreed with the upstream
    `recurrence` column on EVERY COAD row — the handful that appeared to pass
    did so by coincidence (0.11 is both 1/9 and round(4/35, 2)). Dropping
    `excluded` as well gives COAD 9 and KIRC 17, and the recurrence column then
    reproduces exactly on all 26,546 rows of all 21 cancers. The other 19
    cancers are unaffected: they either have no excluded rows, or (BRCA) their
    excluded biologies also occur un-excluded, which is why no warning ever
    fired there.

    Note this is per-ROW, not per-study: PXD023805_JPST001069_faims has 16 of
    its 17 biologies excluded but keeps `172T_KRAS_G12V`, which really does
    appear in 81 COAD peptide rows.
    """
    return str(row.get('special_note') or '').strip().lower() == 'excluded'


def implied_cohort_size(enhanced_file, limit=400):
    """Recover the cohort size behind the upstream `recurrence` column.

    `{CANCER}_final_enhanced.txt` ships a precomputed `recurrence` per peptide,
    rounded to 2 dp, alongside the `samples` list it was computed from. For the
    true cohort size D, `round(len(samples)/D, 2) == recurrence` holds on every
    row; a wrong D breaks on at least one. Returns the smallest D that fits all
    rows, or None when no single value does (so the caller can't act on a guess).

    This is an independent cross-check on the denominator we derive ourselves
    from metadata.txt — it comes from upstream, not from our own counting.
    """
    pairs = []
    try:
        with open(enhanced_file, 'r', newline='') as f:
            for r in csv.DictReader(f, delimiter='\t'):
                rec = safe_float(r.get('recurrence'))
                if rec is None:
                    continue
                k = len([x for x in (r.get('samples') or '').split(',') if x.strip()])
                if k:
                    pairs.append((k, rec))
    except OSError:
        return None
    if not pairs:
        return None
    for d in range(1, limit + 1):
        if all(round(k / d, 2) == rec for k, rec in pairs):
            return d
    return None


def check_cohort_size(code, enhanced_file, total_conditions):
    """Warn when our cohort disagrees with the one upstream `recurrence` used.

    A mismatch means metadata.txt still lists samples whose peptides were never
    searched (beyond the `phase2_` and `special_note=excluded` rows we already
    drop), so this cancer's per-HLA "n / N" denominators are inflated.

    As of 2026-12-24 this should fire for NO cancer. The two long-standing
    offenders, COAD (35 vs 9) and KIRC (18 vs 17), were resolved by also
    dropping `special_note=excluded` rows — see `is_excluded_row`.

    Correcting an earlier note here: it is NOT true that studies PXD028309 and
    PXD023805_JPST001069_faims are simply absent from the enhanced table.
    PXD028309 is (all 10 of its biologies are excluded), but PXD023805 keeps
    `172T_KRAS_G12V`, which appears in 81 COAD peptide rows. The filter is
    per-row on `special_note`, never per-study.

    Deliberately a warning, not a hard failure: the daily rebuild must keep
    shipping every cancer even if upstream changes its exclusion marking.
    """
    implied = implied_cohort_size(enhanced_file)
    if implied is None:
        print(f'    [warn] {code}: could not recover cohort size from recurrence column')
    elif implied != total_conditions:
        print(f'    [WARN] {code}: cohort size {total_conditions} from metadata, but the '
              f'upstream recurrence column implies {implied} - per-HLA denominators '
              f'are likely inflated for this cancer. Needs the searched-sample list.')
    return implied


def load_metadata(filepath):
    """Load metadata.txt to get per-condition HLA types.

    The unit of the cohort is the `biology` column: a biological CONDITION, not
    a patient. COAD's nine are 172T_KRAS_G12V, CRC-01/03/04/05/08, PDX146 and
    two conditions of one cell line (HCT 116 and HCT 116 + 5-AZA), so calling
    them patients was wrong in both directions. Renamed throughout 2026-12-24;
    no patient identifier exists anywhere in the upstream data.
    Returns: {sample_name: set_of_hla_alleles}, total_unique_conditions, per_hla_condition_count

    Phase-2 rows (see `is_phase2_row`) and `special_note=excluded` rows (see
    `is_excluded_row`) are both skipped entirely, so the cohort here matches the
    one Frank's upstream `recurrence` column is computed over. Both filters are
    required: with phase-2 alone, COAD and KIRC disagreed with `recurrence` on
    every row.
    """
    sample_hlas = {}
    condition_hlas = defaultdict(set)  # biological condition -> set of alleles
    conditions = set()
    skipped_phase2 = 0
    skipped_excluded = 0

    with open(filepath, 'r') as f:
        reader = csv.DictReader(f, delimiter='\t')
        for row in reader:
            sample = row.get('sample', '').strip()
            biology = row.get('biology', '').strip()
            hla_str = row.get('HLA', '').strip().strip('"')
            if not sample:
                continue
            if is_phase2_row(row):
                skipped_phase2 += 1
                continue
            if is_excluded_row(row):
                skipped_excluded += 1
                continue
            conditions.add(biology or sample)
            alleles = set()
            if hla_str:
                for a in hla_str.split(','):
                    norm = normalize_hla(a.strip())
                    if norm:
                        alleles.add(norm)
            sample_hlas[sample] = alleles
            condition_hlas[biology or sample] |= alleles

    # Count how many unique conditions carry each allele. `alleles` is a set, so a
    # condition homozygous at a locus (the raw HLA string lists the allele twice)
    # is counted once — this is NOT where denominators get inflated.
    hla_condition_count = defaultdict(int)
    for pat, alleles in condition_hlas.items():
        for a in alleles:
            hla_condition_count[a] += 1

    if skipped_phase2:
        print(f'    skipped {skipped_phase2} phase2_ metadata rows (no peptide data yet)')
    if skipped_excluded:
        print(f'    skipped {skipped_excluded} special_note=excluded metadata rows (dropped upstream)')

    return sample_hlas, len(conditions), dict(hla_condition_count)


# Canonical tokens that must never be treated as "the gene" — variant_type values
# and format markers that used to sneak through the old suffix regex.
_NOT_GENE_TOKENS = {
    'missense_variant', 'frameshift_variant', 'stop_gained', 'stop_lost',
    'start_lost', 'inframe_insertion', 'inframe_deletion', 'splice_donor_variant',
    'splice_acceptor_variant', 'synonymous_variant', 'nuORF', 'nuorf',
    'anti-sense', 'sense', 'True', 'False', 'None', 'none', 'nan',
}

# Gene aliases — maps raw forms to a canonical display name. Used both for clean
# display and (mirrored in the frontend) for alias-aware search.
GENE_ALIASES = {
    'L1_ORF2': 'LINE1 ORF2',
    'L1-ORF2': 'LINE1 ORF2',
    'L1-orf2': 'LINE1 ORF2',
    'L1_orf2': 'LINE1 ORF2',
    'LINE-1': 'LINE1',
    'LINE_1': 'LINE1',
}


def canonicalize_gene(name):
    """Map raw gene tokens to canonical display form using GENE_ALIASES."""
    if not name:
        return name
    return GENE_ALIASES.get(name, name)


def modify_source_string(source):
    """Mirror of Frank's launch_portal_app.modify_source_string.

    Returns the unique source-record substring when the row maps to exactly
    one structured annotation, the literal sentinel ``'not_unique'`` when
    multiple candidates remain after stripping nc/nuORF noise, or the
    original source when nothing else applies.

    Used to gate per-class differential plots: only unique mappings get
    junction-/TE-level plots (matching how Frank's Dash app behaves)."""
    if not source:
        return source
    pat = re.compile(r'ENSG(\d+)\|ENST(\d+)\|')
    if ';' in source:
        sources = source.split(';')
        tmp = [item for item in sources if pat.search(item)]
        if len(tmp) == 1:
            source = tmp[0]
        elif len(tmp) > 1:
            return 'not_unique'
    if ';' in source:
        sources = source.split(';')
        tmp = [item for item in sources if 'nuORF' not in item and 'nc|' not in item]
        source = ';'.join(tmp)
        if ';' in source:
            return 'not_unique'
    return source


def compute_diff_plot(cls, source, code):
    """For non-canonical classes with unique mapping, derive the per-class
    differential-plot filename(s) Frank's NeoVerse pipeline produces.

    Returns a dict the frontend can consume directly, or None when the row
    falls back to gene-level expression (current default).

      splicing               -> {kind:'splicing', splicing:'CODE_COORDS_splicing.png'}
      ERV                    -> {kind:'erv',      erv:'CODE_TE_expr.png'}
      TE_chimeric_transcript -> {kind:'both',     splicing:..., erv:...}
    """
    if not source or cls not in ('splicing', 'ERV', 'TE_chimeric_transcript'):
        return None
    src = modify_source_string(source)
    if not src or src == 'not_unique':
        return None
    parts = src.split('|')
    try:
        if cls == 'splicing':
            coords = parts[0]
            if not re.match(r'^chr[\dXYM]+:\d+-\d+$', coords):
                return None
            return {'kind': 'splicing', 'splicing': f'{code}_{coords}_splicing.png'}
        if cls == 'ERV':
            erv = parts[0]
            if not erv:
                return None
            return {'kind': 'erv', 'erv': f'{code}_{erv}_expr.png'}
        if cls == 'TE_chimeric_transcript':
            coords = parts[0]
            te_info = parts[7] if len(parts) > 7 else ''
            te_pieces = te_info.split(',')
            if not re.match(r'^chr[\dXYM]+:\d+-\d+$', coords) or len(te_pieces) < 2:
                return None
            erv = te_pieces[1]
            return {
                'kind': 'both',
                'splicing': f'{code}_{coords}_splicing.png',
                'erv': f'{code}_{erv}_expr.png',
            }
    except (IndexError, AttributeError):
        return None
    return None


def parse_variant_entries(src):
    """Parse the variant-format sub-records from a `source` string.

    Each variant entry has the shape:
      GENE|p.PROTEIN_CHANGE|N|FLOAT|ENSG|chr:start-end|REF/ALT|variant_type

    Returns a list of dicts — may be multiple (e.g. KRAS/NRAS double-hit).
    """
    if not src:
        return []
    out = []
    for piece in re.split(r';', src):
        parts = piece.split('|')
        if len(parts) < 8:
            continue
        # Heuristic: a variant record starts with a gene symbol and has p.XXX in slot 1
        if not re.match(r'^p\.', parts[1] or ''):
            continue
        vt = parts[-1].strip()
        if vt not in _NOT_GENE_TOKENS and not vt.endswith('_variant'):
            # Allow e.g. "frameshift_variant" but reject non-variant tails.
            continue
        out.append({
            'gene': parts[0].strip(),
            'protein_change': parts[1].strip(),
            'af_count': parts[2].strip(),
            'af_ratio': parts[3].strip(),
            'ensg': parts[4].strip(),
            'location': parts[5].strip(),
            'ref_alt': parts[6].strip(),
            'variant_type': vt,
        })
    return out


# UniProt mnemonic organism-code suffixes seen in this dataset, mapped to a clean,
# properly spaced label. This table is the DISPLAY SOURCE OF TRUTH for any code it
# lists; `OS=` is used only for codes it does not (see parse_pathogen_entry).
#
# ⚠⚠ THE MNEMONIC IS GENUS+SPECIES, NOT A WORD YOU CAN GUESS. `NIACI` said
# "Neisseria cinerea" here until 2026-12-17 — a plausible expansion of N-I-A-C-I,
# and wrong: it is NIA+CI = *Niallia circulans*, proven by 86 rows of this very
# dataset carrying `OS=Nialliacirculans OX=1397`. *Neisseria cinerea* would be
# NEICI. The error survived because the neighbouring codes really are Neisseria
# (NEIMU/NEIMA), so it pattern-matched; 109 peptide rows in ESCA/OV/STAD were
# served under the wrong genus — in fact the wrong phylum (Niallia, ex-Bacillus,
# is a Gram-positive firmicute; Neisseria is a Gram-negative proteobacterium).
# Reported by Frank while proofreading the manuscript.
#
# ⭐ NEVER add or edit a row here from the look of the code. Take the name from a
# row's own `OS=`/`OX=` and record the taxid. `check_organism_codes()` runs every
# build and will contradict you if you guess.
#
# ⭐ EVERY taxid below was confirmed against UniProt's own taxonomy service
# (rest.uniprot.org/taxonomy/<taxid>.json), whose `mnemonic` field returns the very code
# used as the key here -- so the code->organism pairing is checked against the authority
# that mints the codes, not inferred from the name. Re-verify the same way before you
# change a row; the peptide accessions themselves are TrEMBL and go inactive, so they
# cannot be used for this.
# Codes measured present in the data, with the NCBI taxid each row's OX= carries:
ORGANISM_CODES = {
    #  code       human label                                  NCBI taxid (from OX=)
    'FUSNU': ('Fusobacterium nucleatum',                      1316586),   # strain CTI-5
    'NIACI': ('Niallia circulans',                            1397),      # ex-Bacillus circulans
    'HELPJ': ('Helicobacter pylori',                          85963),     # strain J99/ATCC 700824
    'HCMVM': ('Human cytomegalovirus (Merlin)',               295027),
    'HCMVA': ('Human cytomegalovirus (AD169)',                10360),
    'EBVB9': ('Epstein-Barr virus (B95-8)',                   10377),
    'HBVCJ': ('Hepatitis B virus (genotype C, ayr)',          928302),
    'HBVC1': ('Hepatitis B virus (genotype C, adr)',          482133),
    'HBVD3': ('Hepatitis B virus (genotype D, ayw)',          490133),
    'HPV16': ('Human papillomavirus type 16',                 333760),
    'HPV18': ('Human papillomavirus type 18',                 333761),
    # ⚠ UniProt's "9XXXX" codes are UNCLASSIFIED-at-rank buckets, not species. Each
    # happens to carry exactly one species in this dataset (verified: one OS= and one
    # OX= per code), so naming them is more useful than "Unclassified Bacteria" — but
    # that is a property of today's data, not of the code. `check_organism_codes()`
    # warns if a second species ever appears under one, at which point revert the row
    # to the generic label rather than picking a winner.
    '9CLOT': ('Clostridium intestinale',                      36845),
    '9BACT': ('Campylobacter ureolyticus',                    883165),    # strain ACS-301-V-Sch3
    # Codes NOT currently present in the data, kept because upstream may emit them.
    # taxid None = never seen here, so check_organism_codes cannot verify them; if one
    # starts appearing, the guard will ask you to record its taxid.
    'HELPY': ('Helicobacter pylori',                          None),
    'NEIMU': ('Neisseria mucosa',                             None),
    'NEIMA': ('Neisseria meningitidis',                       None),
    'NEICI': ('Neisseria cinerea',                            None),      # what NIACI was mistaken for
    'HCMV':  ('Human cytomegalovirus',                        None),
    'HHV1':  ('Human herpesvirus 1',                          None),
    'HHV4':  ('Epstein-Barr virus',                           None),
    'HHV5':  ('Human cytomegalovirus',                        None),
    'HBV':   ('Hepatitis B virus',                            None),
    'HCV':   ('Hepatitis C virus',                            None),
    '9VIRU': ('Unclassified Virus',                           None),
    '9FIRM': ('Unclassified Firmicutes',                      None),
    '9GAMM': ('Unclassified Gammaproteobacteria',             None),
}


def organism_label(code):
    """Curated display name for a UniProt mnemonic, or '' if we have none."""
    entry = ORGANISM_CODES.get(code)
    return entry[0] if entry else ''


def organism_taxid(code):
    """NCBI taxid this label was VERIFIED against, or None if never seen in the data."""
    entry = ORGANISM_CODES.get(code)
    return entry[1] if entry else None


_BUCKET_CODES = ('9BACT', '9CLOT', '9VIRU', '9FIRM', '9GAMM')


#  Organism identity learned from the data by derive_organism_names(), keyed by UniProt
#  mnemonic: {code: (label, taxid, raw_os, bare_rows)}. main() fills this before any
#  pathogen row is parsed. Left empty (direct calls, tests, a cancer parsed in isolation)
#  parse_pathogen_entry just falls back to ORGANISM_CODES -- degraded, never wrong.
_LEARNED_ORGANISMS = {}


def set_learned_organisms(learned):
    """Install the data-derived organism map for this build."""
    _LEARNED_ORGANISMS.clear()
    _LEARNED_ORGANISMS.update(learned or {})


def split_squashed_binomial(code, squashed):
    """Restore the genus/species space in a space-stripped OS= value, using the
    UniProt mnemonic as the key. Returns a spaced name, or '' if it cannot be done.

    Upstream strips the spaces out of OS=, so "Niallia circulans" arrives as
    "Nialliacirculans" and the genus/species break falls between two lowercase
    letters, where no regex can find it. But the mnemonic ITSELF encodes where it
    is: UniProt builds the code as the first 3 letters of the genus plus the first
    2 of the species (the 5th char is sometimes a strain marker instead). So
    NIACI = NIA + CI tells us the species starts at the "ci" in "...liacirculans",
    and the name reassembles exactly.

    ⭐ This is what makes the organism parse self-correcting: it reads the identity
    out of the row rather than out of a hand-written table someone had to guess at.
    NIACI was wrong in that table for years precisely because a human expanded the
    mnemonic by eye.

    It returns '' rather than guessing when the mnemonic does not fit the name --
    which is also how viral codes exclude themselves (HCMVM does not prefix
    "Humancytomegalovirus"), since they are not genus+species at all.
    """
    if not code or not squashed or len(code) < 4 or not code[:3].isalpha():
        return ''
    low = squashed.lower()
    genus_pre = code[:3].lower()
    if not low.startswith(genus_pre):
        return ''          # mnemonic and name disagree -> not a binomial we can trust
    # Prefer the 2-letter species prefix; fall back to 1 letter when char 5 is a
    # strain marker (HELPJ = HELicobacter Pylori J99).
    for sp in (code[3:5].lower(), code[3:4].lower()):
        if not sp or not sp.isalpha():
            continue
        start = len(genus_pre) + 1          # a genus is longer than its 3-letter prefix
        idx = low.find(sp, start)
        if idx > start:
            genus, species = squashed[:idx], squashed[idx:]
            # Break a trailing strain token off too: "nucleatumCTI-5" -> "nucleatum CTI-5".
            species = re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', species)
            return f'{genus} {species}'
    return ''


def derive_organism_names(enhanced_files):
    """Learn code -> (display name, taxid) from the data's own OS=/OX= fields.

    THE POINT OF THIS FUNCTION. A pathogen row names its organism in one of two
    ways: a full `OS=...OX=...` block, or a bare `ACC_CODE` stem with neither. The
    build used to serve those two shapes from two different sources -- the stem from
    a hand-maintained table, the block from the raw string -- so one organism could
    appear under two labels, and a mistyped table row shipped a wrong genus on every
    bare-stem peptide. Instead, read the identity ONCE from the rows that do carry
    it, and give every row of that code the same answer. The 109 NIACI peptides with
    no OS= are then named by their own 86 siblings that have it, with no human in the
    loop and nothing to keep in sync.

    ORGANISM_CODES stays, demoted to two honest jobs: preferred spelling when it
    agrees with the data (it trims strain suffixes and reads better), and the only
    source for codes that carry no OS= anywhere in the dataset.
    """
    stem = re.compile(r'^([A-Z0-9]+)_([A-Z0-9]{3,5})')
    names = defaultdict(Counter)      # code -> squashed OS= -> rows
    taxids = defaultdict(Counter)     # code -> OX= -> rows
    bare = Counter()                  # code -> rows with no OS= at all
    for path in enhanced_files:
        try:
            fh = open(path, 'r', encoding='utf-8', errors='replace')
        except OSError:
            continue
        with fh:
            for row in csv.DictReader(fh, delimiter='\t'):
                if (row.get('typ') or '').strip() != 'pathogen':
                    continue
                head = (row.get('source') or '').split(';', 1)[0]
                parts = head.split('|')
                rest = parts[2] if len(parts) > 2 else head
                m = stem.match(rest)
                if not m:
                    continue
                code = m.group(2)
                os_m = re.search(r'OS=([^=]+?)(?=[A-Z]{2}=|$)', rest)
                ox_m = re.search(r'OX=(\d+)', rest)
                if os_m:
                    names[code][os_m.group(1).strip()] += 1
                else:
                    bare[code] += 1
                if ox_m:
                    taxids[code][ox_m.group(1)] += 1

    learned = {}
    for code in set(names) | set(bare):
        observed = names[code].most_common(1)
        raw = observed[0][0] if observed else ''
        taxid = taxids[code].most_common(1)[0][0] if taxids[code] else None
        curated, curated_taxid = ORGANISM_CODES.get(code, ('', None))
        #  Preference order: a curated spelling the data agrees with, then the name
        #  the data itself gives (space-restored via the mnemonic), then curated with
        #  no taxid to check it against, then the raw squashed string, then the code.
        if curated and taxid and str(curated_taxid) == taxid:
            label = curated
        elif raw:
            label = split_squashed_binomial(code, raw) or curated or raw
        else:
            label = curated or code
        learned[code] = (label, taxid, raw, bare[code])
    return learned


def check_organism_codes(enhanced_files):
    """Warn when ORGANISM_CODES contradicts the OS=/OX= evidence in the raw data.

    This exists because `NIACI` read "Neisseria cinerea" for the lifetime of the
    portal while 86 rows of the same dataset carried `OS=Nialliacirculans OX=1397`.
    Nothing compared the two, so 109 peptide rows went out under the wrong genus
    until a collaborator proof-reading the manuscript happened to notice. The map is
    hand-maintained and the mnemonics look guessable, so the only durable defence is
    to check it against the data on every build.

    Three distinct warnings, because they need different fixes:
      - CONTRADICTS  the table disagrees with OS= -> the table is probably wrong
      - unlisted     a code with no table entry  -> readers may see a raw mnemonic
      - ambiguous    one code, several species   -> an "unclassified" bucket that can
                     no longer carry a single specific name (revert it to generic)

    ⚠ LIMIT, know it before trusting a clean run: the TAXID is what gets verified, so a
    label whose text is wrong but whose taxid is right passes silently. That is an
    acceptable blind spot because every realistic way of reintroducing the NIACI error is
    still caught -- guessing a name leaves taxid None (caught), a guessed taxid mismatches
    OX= (caught), and omitting the code entirely is caught -- whereas a name/taxid
    comparison by text fired on 6 of 13 correct codes and would have been ignored.

    Like check_cohort_size, deliberately warnings: the daily rebuild must keep
    shipping. Returns the evidence map so callers/tests can assert on it.
    """
    stem = re.compile(r'^([A-Z0-9]+)_([A-Z0-9]{3,5})')
    evidence = defaultdict(lambda: defaultdict(set))   # code -> name -> {taxids}
    no_os = Counter()
    for path in enhanced_files:
        try:
            fh = open(path, 'r', encoding='utf-8', errors='replace')
        except OSError:
            continue
        with fh:
            for row in csv.DictReader(fh, delimiter='\t'):
                if (row.get('typ') or '').strip() != 'pathogen':
                    continue
                head = (row.get('source') or '').split(';', 1)[0]
                parts = head.split('|')
                rest = parts[2] if len(parts) > 2 else head
                m = stem.match(rest)
                if not m:
                    continue
                code = m.group(2)
                os_m = re.search(r'OS=([^=]+?)(?=[A-Z]{2}=|$)', rest)
                ox_m = re.search(r'OX=(\d+)', rest)
                if os_m:
                    evidence[code][os_m.group(1).strip()].add(ox_m.group(1) if ox_m else '?')
                else:
                    no_os[code] += 1

    problems = 0
    for code in sorted(set(evidence) | set(no_os)):
        names = sorted(evidence.get(code, {}))
        observed = {t for n in names for t in evidence[code][n] if t != '?'}
        entry = ORGANISM_CODES.get(code)
        if entry is None:
            if no_os[code]:
                # Only these rows actually reach a reader as a bare mnemonic.
                print(f'    [WARN] organism code {code!r} is not in ORGANISM_CODES and '
                      f'{no_os[code]} row(s) carry no OS= - those rows will display the '
                      f'raw code. Evidence from other rows: {names or "none"} '
                      f'taxid {sorted(observed) or "none"}')
                problems += 1
            continue
        label, known_taxid = entry
        if len(names) > 1 and code in _BUCKET_CODES:
            print(f'    [WARN] organism code {code!r} now covers {len(names)} species '
                  f'({names[:3]}) but is labelled {label!r}. It is an unclassified bucket - '
                  f'revert it to a generic label rather than naming one of them.')
            problems += 1
            continue
        #  ⭐ COMPARE TAXIDS, NOT NAMES. An earlier version of this guard compared the
        #  label against OS= as text and fired on 6 of 13 codes -- because OS= carries
        #  filler the curated label drops ("...virus(strainAD169)" vs "...virus (AD169)",
        #  "genotypeCsubtypeadr" vs "genotype C, adr"). A checker that cries wolf is
        #  precisely how the NIACI error survived for years, so the comparison has to be
        #  exact. OX= is an unambiguous NCBI identifier; the human label is then free to
        #  read well without tripping anything.
        #  ⭐ THE CHECK THAT NEEDS NO TAXID AT ALL. UniProt builds the mnemonic from the
        #  organism's own name, so a curated label that cannot produce its own code is
        #  self-evidently wrong -- "Neisseria cinerea" yields NEICI, never NIACI. This
        #  would have caught the original error on the day it was typed, with no OX= and
        #  no network lookup, and it closes the one hole the taxid check leaves open (a
        #  wrong name paired with a right taxid). Silent for viral and 9XXXX codes,
        #  which are not genus+species and whose split the function declines.
        for name in names:
            if split_squashed_binomial(code, name) and not split_squashed_binomial(
                    code, label.replace(' ', '')):
                print(f'    [WARN] organism code {code!r} is labelled {label!r}, but that '
                      f'name does not yield the mnemonic {code!r} (UniProt builds it from '
                      f'genus+species). The data says OS={name!r}. ORGANISM_CODES is '
                      f'probably WRONG - expand the code from the data, never by eye.')
                problems += 1
                break
        if not observed:
            continue
        if known_taxid is None:
            print(f'    [WARN] organism code {code!r} is labelled {label!r} with no taxid '
                  f'recorded, but the data now carries OX={sorted(observed)} ({names[:1]}). '
                  f'Confirm the label and record the taxid in ORGANISM_CODES.')
            problems += 1
        elif str(known_taxid) not in observed:
            print(f'    [WARN] organism code {code!r} is labelled {label!r} (taxid '
                  f'{known_taxid}) but the data says OX={sorted(observed)} -> {names[:1]}. '
                  f'ORGANISM_CODES is probably WRONG. Do not guess the expansion; take '
                  f'the name from OS= and record the taxid.')
            problems += 1
    if not problems:
        print(f'    [ok] organism codes agree with OS=/OX= evidence '
              f'({len(evidence)} code(s) cross-checked)')
    return evidence


def parse_pathogen_entry(src):
    """Parse UniProt-style pathogen source.

    Two shapes exist in the raw data:
      - minimal:  tr|U7T4X1|U7T4X1_FUSNU
      - full:     tr|ACC|NAME Long protein desc OS=Fuso... OX=123 GN=... PE=4 SV=1
    Returns a dict the drawer can render (organism, protein, accession, gene).
    """
    if not src:
        return None
    head = src.split(';', 1)[0]  # primary entry
    pipe_parts = head.split('|')
    accession = pipe_parts[1] if len(pipe_parts) > 1 else ''
    rest = pipe_parts[2] if len(pipe_parts) > 2 else head

    def grab(tag):
        m = re.search(rf'{tag}=([^=]+?)(?=[A-Z]{{2}}=|$)', rest)
        return m.group(1).strip() if m else ''

    organism = grab('OS')
    gene = grab('GN')
    protein = rest
    # Strip away the TAG= trailers so the protein name is readable.
    protein = re.sub(r'(OS|OX|GN|PE|SV)=.*$', '', protein).strip()

    # Fallback: most rows lack OS=. The name stem (e.g. U7T4X1_FUSNU) encodes
    # the organism via a UniProt mnemonic suffix.
    # UniProt organism codes are 3-5 chars — cap at 5 so we don't eat into
    # the protein description (e.g. "FUSNU" + "DUF4132..." would greedy-match).
    code = ''
    organism_from_table = False
    m = re.match(r'^([A-Z0-9]+)_([A-Z0-9]{3,5})', protein)
    if m:
        code = m.group(2)
        #  ⭐ THE TABLE WINS over OS= for any code it lists. It used to be the other way
        #  round -- OS= first, table only as a fallback -- which split every organism into
        #  TWO labels depending on whether a given row happened to carry OS=:
        #    "Fusobacterium nucleatum" (601 rows) AND "Fusobacteriumnucleatum CTI-5" (252)
        #    "Niallia circulans"       (109)      AND "Nialliacirculans"             (86)
        #    "Unclassified Clostridium" (75)      AND "Clostridiumintestinale"       (62)
        #  So the atlas advertised ~23 microbes while containing ~11, and any count or
        #  filter keyed on organism was wrong for nearly every pathogen. The raw OS= value
        #  is space-stripped upstream ("OS=Nialliacirculans") and NO regex can restore the
        #  genus/species break -- it falls between two lowercase letters -- so the curated
        #  label is the only clean source. OS= still serves codes the table lacks.
        #  Learned-from-data first, curated table second, raw OS= third. The learned
        #  entry already folds in the curated spelling where the taxids agree, so this
        #  single lookup gives every row of a code the SAME answer whether or not that
        #  particular row carried OS=. That identity -- one code, one label -- is the
        #  thing the old two-path version could not promise.
        if code in _LEARNED_ORGANISMS:
            organism = _LEARNED_ORGANISMS[code][0]
            organism_from_table = True
        elif code in ORGANISM_CODES:
            organism = organism_label(code)
            organism_from_table = True
        elif not organism:
            organism = code
        # Strip the accession_code prefix so `protein` reads as a description,
        # or stays empty for the minimal form (name==stem).
        if protein == m.group(0):
            protein = ''
        else:
            protein = protein[len(m.group(0)):].lstrip(' _')

    # Heuristic re-spacing for the squashed description/organism fields.
    # Break before capitals, before digits after letters, and after digits.
    def _respace(s):
        s = re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', s)
        s = re.sub(r'(?<=[A-Za-z])(?=\d)', ' ', s)
        s = re.sub(r'(?<=\d)(?=[A-Za-z])', ' ', s)
        return s
    if protein:
        protein = _respace(protein)
    #  ⚠ Only ever respace an organism name that came from the raw squashed OS= field.
    #  A curated label is already correct, and _respace BREAKS it: the digit rule turns
    #  "(AD169)" into "(AD 169)", "(B95-8)" into "(B 95-8)" and "J99" into "J 99" -- which
    #  is exactly how the old build shipped "Human cytomegalovirus (AD 169)".
    if organism and not organism_from_table:
        organism = _respace(organism)
    #  ⭐ Ship the identity alongside the label. `organism` is a trimmed display name
    #  ("Fusobacterium nucleatum", not "...CTI-5"), so without these two fields the strain
    #  detail and the means of checking the label would both be lost. `taxid` is the
    #  authoritative NCBI id; `organismRaw` is what the row itself said. Anyone can now
    #  audit a label without rerunning the build -- which is what was missing when NIACI
    #  said "Neisseria cinerea" and nothing in the output contradicted it.
    learned = _LEARNED_ORGANISMS.get(code)
    return {
        'accession': accession,
        'protein': protein,
        'organism': organism,
        'code': code,
        'gene': gene,
        'taxid': (learned[1] if learned else None) or (
            str(organism_taxid(code)) if organism_taxid(code) else ''),
        'organismRaw': (learned[2] if learned else ''),
    }


def clean_gene(row, transcript_map=None):
    """Extract clean gene symbol from source/gene_symbol fields.

    Class-aware: variant rows use the structured GENE|p.X|... block;
    pathogen rows fall back to the organism name; other classes use
    gene_symbol first, a suffix-regex on `source`, and finally resolve
    any ENST in the source via `transcript_map` (pre-computed Ensembl
    REST lookup) so nuORF / splicing rows show the real parent gene
    instead of "—".
    """
    cls = (row.get('typ') or '').strip()
    src = row.get('source', '') or ''

    # Variant class: always prefer the structured record (fixes "missense_variant" bug).
    if cls == 'variant':
        variants = parse_variant_entries(src)
        genes = []
        for v in variants:
            g = canonicalize_gene(v['gene'])
            if g and g not in genes:
                genes.append(g)
        if genes:
            return '/'.join(genes[:3])

    # Pathogen class: organism is a better label than the opaque accession.
    if cls == 'pathogen':
        pa = parse_pathogen_entry(src)
        if pa:
            if pa['organism']:
                return pa['organism']
            if pa['protein']:
                return pa['protein'][:60]
            if pa['accession']:
                return pa['accession']

    g = row.get('gene_symbol', '')
    if g and g != 'nan' and g != 'None':
        # May be a Python list repr
        val = safe_eval(g)
        if isinstance(val, (list, tuple)):
            names = [canonicalize_gene(str(x).strip()) for x in val
                     if x and str(x).strip() not in ('nan', 'None', '')]
            return '/'.join(dict.fromkeys(names).keys())  # dedup preserving order
        return canonicalize_gene(str(g).strip())

    # Fallback suffix-regex parse on source (guarded against variant_type tails
    # and purely-numeric trailers that slipped through before).
    if src and src != 'nan':
        found = []
        for piece in re.split(r'[;,]', src):
            m = re.findall(r'\|([A-Za-z0-9\-_.]+)\s*$', piece)
            for hit in m:
                if (hit and not hit.startswith('ENS')
                        and hit not in found
                        and hit not in _NOT_GENE_TOKENS
                        and not hit.endswith('_variant')
                        and not re.fullmatch(r'-?\d+(?:\.\d+)?', hit)):
                    found.append(canonicalize_gene(hit))
        if found:
            return '/'.join(found[:3])

    # Last resort: resolve any ENST in the source to its parent gene via the
    # pre-built transcript_map (Ensembl REST batch lookup). Keeps nuORF and
    # splicing rows from showing an empty gene when all we have is ENST.
    if transcript_map and src:
        for enst in re.findall(r'ENST\d+', src):
            info = transcript_map.get(enst)
            if info and info.get('gene_symbol'):
                return canonicalize_gene(info['gene_symbol'])
    return ''


def extract_ensg(row):
    """Extract first ENSG ID from ensgs or source fields."""
    ensgs = row.get('ensgs', '')
    if ensgs and ensgs != 'nan':
        val = safe_eval(ensgs)
        if isinstance(val, (list, tuple)):
            for e in val:
                e = str(e).strip()
                if e.startswith('ENSG'):
                    return e
        elif isinstance(ensgs, str) and ensgs.startswith('ENSG'):
            return ensgs.split(';')[0].split(',')[0].strip()

    src = row.get('source', '')
    if src:
        m = re.search(r'(ENSG\d+)', src)
        if m:
            return m.group(1)
    return ''


def parse_bind_data(row, immuno_lookup):
    """Parse presented_by_each_sample_hla to build per-HLA binding data.
    Returns: hlas list, bind list [[allele, rank%, nM, category, nSamples, immunogenicity], ...]
    """
    pep = row.get('pep', '').strip()
    raw = row.get('presented_by_each_sample_hla', '')
    d = safe_eval(raw)
    if not isinstance(d, dict):
        return [], []

    # Aggregate across samples: for each allele, collect best rank/affinity and count samples
    allele_data = defaultdict(lambda: {'rank': None, 'nm': None, 'cat': None, 'samples': 0})

    for sample_name, hits in d.items():
        if not isinstance(hits, (list, tuple)):
            continue
        seen_alleles = set()
        for h in hits:
            if not isinstance(h, (list, tuple)) or len(h) < 4:
                continue
            allele_raw, rank, nm, cat = h[0], h[1], h[2], h[3]
            if allele_raw is None:
                continue
            allele = normalize_hla(str(allele_raw))
            if not allele:
                continue
            if allele not in seen_alleles:
                seen_alleles.add(allele)
                ad = allele_data[allele]
                ad['samples'] += 1
                r = safe_float(rank)
                n = safe_float(nm)
                c = str(cat).strip() if cat else None
                if r is not None and (ad['rank'] is None or r < ad['rank']):
                    ad['rank'] = r
                    ad['nm'] = n
                    ad['cat'] = c

    hlas = sorted(allele_data.keys(), key=lambda a: (a[:1], a))
    bind = []
    for allele in hlas:
        ad = allele_data[allele]
        cat = ad['cat'] or ''
        immuno_score = immuno_lookup.get((pep, allele))
        bind.append([
            allele,
            round(ad['rank'], 3) if ad['rank'] is not None else None,
            round(ad['nm'], 1) if ad['nm'] is not None else None,
            cat,
            ad['samples'],
            round(immuno_score, 4) if immuno_score is not None else None
        ])

    return hlas, bind


def parse_atlas(row):
    """Parse hla_ligand_atlas field — list of normal tissues where peptide was detected."""
    raw = row.get('hla_ligand_atlas', '')
    val = safe_eval(raw)
    if isinstance(val, (list, tuple)):
        return [str(t).strip() for t in val if t and str(t).strip() not in ('nan', 'None', '')]
    return []


def parse_sc_pert(row):
    """Compute homogeneity from sc_pert field.

    The raw column is usually a bare scalar (e.g. "0.9731") — ~95% of the
    populated rows. A minority encode a list of per-cell-type scores
    (e.g. "[0.8, 0.7, 0.9]"); average those. Earlier versions only handled
    the list case which silently dropped the scalar majority.
    """
    raw = row.get('sc_pert', '')
    if raw is None:
        return None
    s = str(raw).strip()
    if not s or s in ('nan', 'None'):
        return None
    val = safe_eval(s)
    if isinstance(val, (list, tuple)):
        nums = [safe_float(x) for x in val]
        nums = [n for n in nums if n is not None]
        if nums:
            return round(sum(nums) / len(nums), 3)
        return None
    if isinstance(val, (int, float)):
        return round(float(val), 3)
    f = safe_float(s)
    if f is not None:
        return round(f, 3)
    return None


def build_gene_expression_map(enhanced_file):
    """Pre-pass: collect median_tumor/max_median_gtex from self_gene rows,
    keyed by gene symbol AND ENSG so non-self classes can fall back to
    parent-gene expression (e.g. splicing peptides inheriting PMEL's TCGA/GTEx).

    Each value is (tumor, normal, ensg) — we propagate the parent's ENSG so the
    NYU boxplot URL (which needs ENSG + gene) can render for inherited rows."""
    by_gene = {}
    by_ensg = {}
    with open(enhanced_file, 'r', encoding='utf-8') as f:
        for r in csv.DictReader(f, delimiter='\t'):
            if (r.get('typ') or '').strip() != 'self_gene':
                continue
            t = safe_float(r.get('median_tumor'))
            n = safe_float(r.get('max_median_gtex'))
            if t is None and n is None:
                continue
            ensg_raw = (r.get('ensgs') or '').strip()
            ensg = ensg_raw.split(';')[0].split(',')[0] if ensg_raw.startswith('ENSG') else ''
            g = (r.get('gene_symbol') or '').strip()
            if g and g not in ('nan', 'None'):
                by_gene.setdefault(g, (t, n, ensg))
            if ensg:
                by_ensg.setdefault(ensg, (t, n, ensg))
    return by_gene, by_ensg


def process_cancer(code, immuno_lookup, immuno_stats, transcript_map=None, prime_lookup=None):
    enhanced_file = EXTRACTED_DIR / f'{code}_final_enhanced.txt'
    metadata_file = EXTRACTED_DIR / f'{code}_metadata.txt'

    if not enhanced_file.exists():
        print(f'  [skip] {code}: no _final_enhanced.txt')
        return None

    # Load metadata for per-HLA sample totals
    total_conditions = 0
    hla_condition_count = {}
    if metadata_file.exists():
        _, total_conditions, hla_condition_count = load_metadata(metadata_file)
        print(f'  {code}: {total_conditions} conditions, {len(hla_condition_count)} unique HLA alleles in metadata')
        check_cohort_size(code, enhanced_file, total_conditions)

    # Pre-scan for parent-gene expression so non-self classes get a sensible value.
    expr_by_gene, expr_by_ensg = build_gene_expression_map(enhanced_file)

    rows = []
    detail = {}  # peptide -> [addq, intens, extra_dict]
    class_count = {}
    gene_set = set()

    with open(enhanced_file, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f, delimiter='\t')
        for r in reader:
            pep = r.get('pep', '').strip()
            if not pep:
                continue

            cls = r.get('typ', '').strip() or 'self_gene'
            psm = safe_int(r.get('n_psm'))
            score = safe_float(r.get('highest_score'))
            # Abundance = MEDIAN of the per-sample `detailed_intensity` values
            # (Frank's uniform definition — see median_intensity). The old
            # `relative_abundance` column is kept only as a fallback for a row
            # that somehow ships no detailed_intensity; no such row exists in
            # any of the 21 cancers today.
            intens = parse_detailed_intensity(r.get('detailed_intensity', ''))
            n_samples = len(intens)
            abund = median_intensity(intens)
            if abund is None:
                abund = safe_float(r.get('relative_abundance')) or 0
            # `best_pep` is the minimum MaxQuant posterior error probability
            # across the peptide's PSMs (df['PEP'].fillna(1).min() in Frank's
            # post_maxquant.py). It is NOT a q-value: it is unbounded above in
            # practice (worst value across the public tables is 7087.95) and
            # most rows exceed any FDR-style 0.01 cutoff. Exported as
            # `best_pep`; it was mislabelled `qval` until 2026-12-24.
            best_pep = safe_float(r.get('best_pep'))
            recurrence = safe_float(r.get('recurrence'))

            # Expression data
            tumor_raw = r.get('median_tumor', '')
            normal_raw = r.get('max_median_gtex', '')
            tumor_val = safe_eval(tumor_raw)
            normal_val = safe_eval(normal_raw)
            if isinstance(tumor_val, (list, tuple)):
                nums = [safe_float(x) for x in tumor_val if safe_float(x) is not None]
                tumor = nums[0] if nums else None
            else:
                tumor = safe_float(tumor_raw)
            if isinstance(normal_val, (list, tuple)):
                nums = [safe_float(x) for x in normal_val if safe_float(x) is not None]
                normal = nums[0] if nums else None
            else:
                normal = safe_float(normal_raw)

            dep = safe_float(r.get('depmap_median'))
            homo = parse_sc_pert(r)
            uniq = 1 if str(r.get('unique', '')).strip().lower() in ('true', '1') else 0
            gene = clean_gene(r, transcript_map)
            ensg = extract_ensg(r)
            atlas = parse_atlas(r)
            nuorf_type = r.get('nuorf_type', '').strip()
            if nuorf_type in ('nan', 'None', ''):
                nuorf_type = ''
            # lncRNA- and pseudogene-derived ORFs become their own classes. Done
            # here, after nuorf_type is parsed and before `cls` reaches the class
            # counts and the emitted row. `clean_gene()` above reads the RAW typ
            # column, so gene resolution for these rows is unaffected.
            cls = refine_nuorf_class(cls, nuorf_type)

            # Parent-gene expression fallback for non-self classes (splicing,
            # variant, ERV, etc.). Also backfill ENSG so the NYU boxplot URL
            # (which needs ENSG + gene) can resolve. Mark inherited for the UI.
            expr_inherited = False
            if cls != 'self_gene' and tumor is None and normal is None:
                lookup = None
                if ensg:
                    lookup = expr_by_ensg.get(ensg)
                if not lookup and gene:
                    for g_part in gene.split('/'):
                        if g_part in expr_by_gene:
                            lookup = expr_by_gene[g_part]
                            break
                if lookup:
                    tumor, normal, parent_ensg = lookup
                    if parent_ensg and not ensg:
                        ensg = parent_ensg
                    expr_inherited = True

            # Per-HLA binding data with immunogenicity
            hlas, bind = parse_bind_data(r, immuno_lookup)

            # Compute per-HLA recurrency (#detected / #total)
            for b in bind:
                allele = b[0]
                n_detected = b[4]
                n_total = hla_condition_count.get(allele, 0)
                # Append total and recurrency to each bind entry
                b.append(n_total)  # index 6: #Total conditions with this HLA
                hla_rec = round(n_detected / n_total, 4) if n_total > 0 else None
                b.append(hla_rec)  # index 7: per-HLA recurrence
                # index 8: PRIME %rank for THIS allele (lower = more favorable).
                # Looked up on the same (peptide, normalized allele) key as the
                # DeepImmuno score at index 5 — never a best-across-alleles value.
                # Stays None when PRIME has no prediction for this pair; in-house
                # cohorts have no PRIME run at all, so their rows stop at index 7
                # and the frontend reads b[8] as undefined === not available.
                b.append((prime_lookup or {}).get((pep, allele)))

            # Parse additional_query for extended binding predictions.
            #
            # `additional_query` repeats an allele once per sample that carries
            # it, so the same (peptide, allele) prediction arrives many times —
            # 78.6% of panels held duplicates, worst case SKCM EVDPIGHLY with 90
            # entries over 26 distinct alleles. The repeats are byte-identical
            # (verified: 0 of 129,869 distinct pairs ever disagree on
            # rank/nM/category), so collapsing them loses nothing.
            #
            # It is also not in rank order (88.2% of panels), while the drawer
            # shows only the first 12 under a legend promising "sorted by rank
            # (tightest binders first)". Together those two meant 11.2% of
            # peptides displayed something other than their 12 tightest alleles
            # — AML FAGEGLRTL hid C*03:03 at rank 0.003 behind B*35:01 at 1.196.
            # Dedupe and sort here so the table, the legend, the "of N" count and
            # the CSV export all agree. (2026-12-23)
            addq_raw = safe_eval(r.get('additional_query', ''))
            addq_by_allele = {}
            if isinstance(addq_raw, (list, tuple)):
                for entry in addq_raw:
                    if isinstance(entry, (list, tuple)) and len(entry) >= 4:
                        allele = normalize_hla(str(entry[0]))
                        if not allele:
                            continue
                        rank = round(safe_float(entry[1]) or 0, 3)
                        row_vals = [
                            allele,
                            rank,
                            round(safe_float(entry[2]) or 0, 1),
                            str(entry[3]) if entry[3] else ''
                        ]
                        # Keep the tightest rank if a future table ever does
                        # disagree, rather than letting file order decide.
                        prev = addq_by_allele.get(allele)
                        if prev is None or rank < prev[1]:
                            addq_by_allele[allele] = row_vals
            addq = sorted(addq_by_allele.values(), key=lambda b: b[1])

            # `intens` (detailed_intensity) was already parsed above, where the
            # abundance median is computed from it.

            # Track immunogenicity lookup stats (diagnostic only).
            for b in bind:
                immuno_stats['total'] += 1
                if b[5] is not None:
                    immuno_stats['hits'] += 1
                if len(b) > 8 and b[8] is not None:
                    immuno_stats['prime_hits'] = immuno_stats.get('prime_hits', 0) + 1

            # Class-specific extras (mutation, pathogen) surfaced in the drawer.
            extra = {}
            src_raw = r.get('source', '') or ''
            if cls == 'variant':
                muts = parse_variant_entries(src_raw)
                if muts:
                    extra['mutations'] = muts
            if cls == 'pathogen':
                pa = parse_pathogen_entry(src_raw)
                if pa:
                    extra['pathogen'] = pa
            if expr_inherited:
                extra['exprInherited'] = True
            # Per-class differential plot filename(s) — only emitted when the
            # source string maps unambiguously to one junction/TE record
            # (matches Frank's Dash launcher logic).
            diff_plot = compute_diff_plot(cls, src_raw, code)
            if diff_plot:
                extra['diffPlot'] = diff_plot
            # If we resolved this row's gene via Ensembl REST (nuORF / splicing
            # fallback), surface the transcript metadata so the hero card can
            # build the robust useast.ensembl.org Gene/Summary URL with
            # ?g=ENSG;r=chr:start-end;t=ENST params.
            if transcript_map:
                for enst in re.findall(r'ENST\d+(?:\.\d+)?', src_raw):
                    info = transcript_map.get(enst.split('.')[0])
                    if info and info.get('ensg'):
                        extra['transcriptMeta'] = {
                            'enst': enst,
                            'ensg': info.get('ensg'),
                            'chrom': info.get('chrom'),
                            'start': info.get('start'),
                            'end': info.get('end'),
                            'strand': info.get('strand'),
                            'gene': info.get('gene_symbol'),
                            'biotype': info.get('biotype'),
                            'displayName': info.get('display_name'),
                        }
                        break  # first resolvable transcript is enough
            # Always include a trimmed source string so power users can see
            # the raw annotation (especially for splicing / ERV / nuORF).
            if src_raw and len(src_raw) < 2000:
                extra['source'] = src_raw.strip()

            # Store detail data keyed by peptide. Use a 3-slot list so the
            # drawer can pull [addq, intens, extra] with simple indexing.
            if addq or intens or extra:
                detail[pep] = [addq, intens, extra]

            # Build the row: 20 columns matching the COL indices in index.html
            # (17 original + recurrence, totalSamples, nSamples)
            row_data = [
                pep,                                                    # 0: pep
                gene,                                                   # 1: gene
                cls,                                                    # 2: cls
                psm,                                                    # 3: psm
                round(score, 1) if score is not None else None,         # 4: score
                round(abund, 4) if abund is not None else None,         # 5: abund
                best_pep,                                               # 6: best_pep
                round(tumor, 2) if tumor is not None else None,         # 7: tumorExp
                round(normal, 2) if normal is not None else None,       # 8: normalExp
                round(dep, 3) if dep is not None else None,             # 9: depmap
                homo,                                                   # 10: homo
                uniq,                                                   # 11: unique
                hlas,                                                   # 12: hlas
                bind,                                                   # 13: bind (now with immunogenicity, #total, recurrence per HLA)
                atlas,                                                  # 14: atlas
                ensg,                                                   # 15: ensg
                nuorf_type,                                             # 16: nuorf
                # New fields:
                round(recurrence, 4) if recurrence is not None else None,  # 17: recurrence (overall)
                total_conditions,                                            # 18: totalSamples (cohort size)
                n_samples,                                                 # 19: nSamples (raw files this peptide was seen in)
            ]

            rows.append(row_data)
            class_count[cls] = class_count.get(cls, 0) + 1
            if gene:
                for g in gene.split('/'):
                    gene_set.add(g)

    # Sort by abundance desc, then score desc
    rows.sort(key=lambda r: (-(r[5] or 0), -(r[4] or 0)))

    # Count safe/unique
    unique_count = sum(1 for r in rows if r[11] == 1)
    safe_count = sum(1 for r in rows if r[11] == 1 and len(r[14]) == 0)

    name, group = CANCER_META.get(code, (code, ''))
    out = {
        'code': code,
        'name': name,
        'group': group,
        'count': len(rows),
        'unique': unique_count,
        'safe': safe_count,
        'classes': class_count,
        'genes': len(gene_set),
        'totalSamples': total_conditions,
        'cols': ['pep', 'gene', 'class', 'psm', 'score', 'abund', 'best_pep',
                 'tumorExp', 'normalExp', 'depmap', 'homo', 'unique', 'hlas',
                 'bind', 'atlas', 'ensg', 'nuorf', 'recurrence', 'totalSamples',
                 'nSamples'],
        'rows': rows,
    }

    # Write main data file
    js_content = f'window.__PD__=window.__PD__||{{}};window.__PD__["{code}"]={json.dumps(out, separators=(",", ":"))};'
    with open(OUT_DIR / f'{code}.js', 'w') as f:
        f.write(js_content)

    # Write detail file (addq + intens per peptide)
    detail_js = f'window.__PD__=window.__PD__||{{}};window.__PD__["{code}_detail"]={json.dumps(detail, separators=(",", ":"))};'
    with open(OUT_DIR / f'{code}_detail.js', 'w') as f:
        f.write(detail_js)

    # Also write JSON versions
    json_dir = Path(os.path.dirname(os.path.abspath(__file__))) / 'data'
    json_dir.mkdir(exist_ok=True)
    with open(json_dir / f'{code}.json', 'w') as f:
        json.dump(out, separators=(',', ':'), fp=f)
    with open(json_dir / f'{code}_detail.json', 'w') as f:
        json.dump(detail, separators=(',', ':'), fp=f)

    print(f'  {code}: {len(rows):>6,} rows, {len(gene_set):>5} genes, {len(detail)} detail entries, {total_conditions} conditions')
    return {
        'code': code, 'name': name, 'group': group,
        'count': len(rows), 'unique': unique_count, 'safe': safe_count,
        'classes': class_count, 'genes': len(gene_set),
        'totalSamples': total_conditions,
    }


def build_summary(cancers):
    total = sum(c['count'] for c in cancers)
    total_unique = sum(c.get('unique', 0) for c in cancers)
    total_safe = sum(c.get('safe', 0) for c in cancers)
    class_tot = {}
    for c in cancers:
        for k, v in c['classes'].items():
            class_tot[k] = class_tot.get(k, 0) + v

    summary = {
        'cancers': cancers,
        'stats': {
            'tumorSpecific': total_unique,
            'totalEntries': total,
            'cancers': len(cancers),
            'molecularSources': len(class_tot),
            'immunopeptidomes': 1823,
            'rnaSeq': 7188,
            'normalControls': 17384,
            'scRNA': 594,
        },
        'classes': class_tot,
        'totals': {
            'targets': total,
            'tumorSpecific': total_unique,
            'genes': sum(c['genes'] for c in cancers),
        },
        'labels': CLASS_LABELS,
    }

    js_content = f'window.__PD__=window.__PD__||{{}};window.__PD__["_summary"]={json.dumps(summary, separators=(",", ":"))};'
    with open(OUT_DIR / '_summary.js', 'w') as f:
        f.write(js_content)

    json_dir = Path(os.path.dirname(os.path.abspath(__file__))) / 'data'
    with open(json_dir / '_summary.json', 'w') as f:
        json.dump(summary, indent=2, fp=f)

    print(f'\nSUMMARY: {total:,} rows across {len(cancers)} cancers')
    print(f'  Tumor-specific: {total_unique:,}')
    print(f'  Safe (unique + no atlas): {total_safe:,}')
    print(f'  Classes: {class_tot}')


CLINICAL_TARGETS_FILE = Path(os.path.dirname(os.path.abspath(__file__))) / 'clinical_targets.json'


def build_search_index(cancer_metas):
    """Walk every per-cancer data file we just wrote and emit a single
    global search index for the homepage typeahead.

    Compact schema (one-letter keys keep gzipped payload small):
      rows[i] = {
        p:peptide, g:gene, e:ensg, c:class, ca:cancer_code,
        h:top_hlas_csv, t:primary_enst, ps:psm_count, re:recurrence,
        m:mutation_label?, pa:pathogen_organism?
      }
      meta = [{k:'cancer'|'class'|'target', ...}]

    Lazy-loaded by the homepage on first focus of the search input.
    """
    json_dir = Path(os.path.dirname(os.path.abspath(__file__))) / 'data'
    rows_out = []
    gene_count = defaultdict(set)  # gene -> {(cancer_code, peptide)} for "X peptides across N cancers" rollups

    for meta in cancer_metas:
        code = meta['code']
        try:
            with open(json_dir / f'{code}.json', encoding='utf-8') as f:
                cd = json.load(f)
            with open(json_dir / f'{code}_detail.json', encoding='utf-8') as f:
                detail = json.load(f)
        except FileNotFoundError:
            continue

        cols = {n: i for i, n in enumerate(cd['cols'])}
        ipep, igene, icls = cols['pep'], cols['gene'], cols['class']
        ihlas, iensg = cols['hlas'], cols['ensg']
        ipsm, irec = cols['psm'], cols['recurrence']

        for r in cd['rows']:
            pep = r[ipep]
            gene = r[igene] or ''
            cls = r[icls] or ''
            ensg = r[iensg] or ''
            hlas = r[ihlas] or []
            psm = r[ipsm] or 0
            rec = r[irec]

            # Per-peptide extras (mutations, pathogen, transcript meta)
            extra = (detail.get(pep) or [None, None, {}])[2] or {}
            enst = ''
            if extra.get('transcriptMeta'):
                enst = extra['transcriptMeta'].get('enst', '') or ''
                enst = enst.split('.')[0]  # strip version

            mut_label = ''
            if cls == 'variant' and extra.get('mutations'):
                bits = []
                for m in extra['mutations'][:2]:
                    g = (m.get('gene') or '').strip()
                    pc = (m.get('protein_change') or '').strip()
                    if g and pc:
                        bits.append(f'{g} {pc}')
                    elif g:
                        bits.append(g)
                mut_label = '/'.join(bits)

            pat_org = ''
            if cls == 'pathogen' and extra.get('pathogen'):
                pat_org = (extra['pathogen'].get('organism') or '').strip()

            entry = {
                'p': pep,
                'g': gene,
                'c': cls,
                'ca': code,
                'ps': psm,
            }
            if ensg:
                entry['e'] = ensg
            if hlas:
                entry['h'] = ','.join(hlas[:6])  # cap to 6 to keep payload small
            if enst:
                entry['t'] = enst
            if rec is not None:
                entry['re'] = rec
            if mut_label:
                entry['m'] = mut_label
            if pat_org:
                entry['pa'] = pat_org
            rows_out.append(entry)

            for g_part in gene.split('/'):
                g_part = g_part.strip()
                if g_part:
                    gene_count[g_part].add((code, pep))

    # Build meta entries: cancers + classes + clinical targets.
    cancer_meta_entries = [
        {
            'k': 'cancer',
            'code': m['code'],
            'name': m['name'],
            'group': m.get('group', ''),
            'count': m.get('count', 0),
        }
        for m in cancer_metas
    ]

    class_meta_entries = [
        {'k': 'class', 'code': k, 'label': v}
        for k, v in CLASS_LABELS.items()
    ]

    target_meta_entries = []
    if CLINICAL_TARGETS_FILE.exists():
        try:
            with open(CLINICAL_TARGETS_FILE, encoding='utf-8') as f:
                tdata = json.load(f)
            for t in tdata.get('targets', []):
                gene = t.get('gene', '').strip()
                if not gene:
                    continue
                # Count how many peptides in the atlas mention this gene (or any alias).
                hits = set()
                for name in [gene] + (t.get('aliases') or []):
                    hits |= gene_count.get(name, set())
                target_meta_entries.append({
                    'k': 'target',
                    'gene': gene,
                    'aliases': t.get('aliases', []),
                    'status': t.get('status', ''),
                    'modality': t.get('modality', []),
                    'indication': t.get('indication', ''),
                    'programs': t.get('programs', ''),
                    'atlasHits': len(hits),
                })
            print(f'  Clinical targets: {len(target_meta_entries)} curated entries '
                  f'({sum(1 for t in target_meta_entries if t["atlasHits"] > 0)} with atlas peptides)')
        except Exception as e:
            print(f'  [warn] clinical_targets.json not loaded: {e}')

    index = {
        'rows': rows_out,
        'meta': cancer_meta_entries + class_meta_entries + target_meta_entries,
        'classLabels': CLASS_LABELS,
    }

    js_content = f'window.__IDX__={json.dumps(index, separators=(",", ":"))};'
    with open(OUT_DIR / '_search_index.js', 'w', encoding='utf-8') as f:
        f.write(js_content)
    with open(json_dir / '_search_index.json', 'w', encoding='utf-8') as f:
        json.dump(index, separators=(',', ':'), fp=f)

    raw_kb = (OUT_DIR / '_search_index.js').stat().st_size / 1024
    print(f'\nSearch index: {len(rows_out):,} rows, {len(index["meta"]):,} meta entries, '
          f'{raw_kb:.0f} KB raw (~{raw_kb / 4:.0f} KB gzipped)')


def main():
    ensure_raw_data()

    print('Loading immunogenicity data...')
    immuno_lookup, prime_lookup, _immuno_load_stats = load_dual_immunogenicity(
        EXTRACTED_DIR / 'final_immunogenicity.txt',
        EXTRACTED_DIR / 'all_deepimmuno_immunogenicity.txt',
    )
    # The portal ships a PRIME %rank column. If the combined table ever goes
    # missing from the Dropbox share, the DeepImmuno-only fallback above would
    # quietly rebuild every data_js/ file with an empty PRIME column and the
    # scheduled job would commit that — the feature would disappear with no
    # error anywhere. Fail loudly instead; the workflow emails its status, so a
    # hard failure is seen, whereas a silent wipe is not.
    # Set IMMUNOVERSE_ALLOW_NO_PRIME=1 to deliberately rebuild without PRIME.
    if not prime_lookup and os.environ.get('IMMUNOVERSE_ALLOW_NO_PRIME', '0') != '1':
        sys.exit(
            "\nFATAL: no PRIME %rank values were loaded.\n"
            f"  Expected: {EXTRACTED_DIR / 'final_immunogenicity.txt'}\n"
            "  That file must be present in the Dropbox share alongside the\n"
            "  *_final_enhanced.txt tables. Refusing to rebuild data_js/, because\n"
            "  doing so would silently blank the portal's PRIME column.\n"
            "  To rebuild without PRIME on purpose: IMMUNOVERSE_ALLOW_NO_PRIME=1\n"
        )

    #  Cross-check the hand-maintained organism table against the data before any
    #  pathogen row is written, so a wrong mnemonic is shouted about at the top of the
    #  build log rather than discovered by a reader of the paper. See the NIACI note on
    #  ORGANISM_CODES for why this guard exists.
    print('Deriving pathogen organism names from the data (OS=/OX=)...')
    _enhanced = sorted(EXTRACTED_DIR.glob('*_final_enhanced.txt'))
    _learned = derive_organism_names(_enhanced)
    set_learned_organisms(_learned)
    for _c, (_lab, _tax, _raw, _bare) in sorted(_learned.items()):
        print(f'    {_c:<6} -> {_lab}' + (f'  (taxid {_tax})' if _tax else '')
              + (f'  [{_bare} row(s) had no OS= and are named from their siblings]'
                 if _bare else ''))
    check_organism_codes(_enhanced)

    print('Resolving transcript -> gene via Ensembl REST (cached)...')
    transcript_map = resolve_transcript_genes(EXTRACTED_DIR)

    immuno_stats = {'hits': 0, 'total': 0}
    print('\nProcessing cancers...')
    cancers = []
    for code in sorted(CANCER_META.keys()):
        print(f'\n--- {code} ---')
        meta = process_cancer(code, immuno_lookup, immuno_stats, transcript_map, prime_lookup)
        if meta:
            cancers.append(meta)

    build_summary(cancers)
    build_search_index(cancers)
    total = immuno_stats['total'] or 1
    pct = 100 * immuno_stats['hits'] / total
    print(f"\nImmunogenicity coverage: {immuno_stats['hits']:,}/{immuno_stats['total']:,} per-HLA binds ({pct:.1f}%)")
    prime_hits = immuno_stats.get('prime_hits', 0)
    print(f"PRIME %rank coverage:    {prime_hits:,}/{immuno_stats['total']:,} per-HLA binds "
          f"({100 * prime_hits / total:.1f}%)")
    print('Done! Updated data_js/ and data/ directories.')


if __name__ == '__main__':
    main()
