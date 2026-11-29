## NYC TLC Trip Record Data

Yellow taxi trip records are the primary demand signal Hexfare plans to replay for Manhattan evening simulations. This note covers where the files live today, which schema fields exist in which eras, licensing, a concrete Friday-evening window with measured volumes, and privacy context for `data/tlc.py`, `sim/world.py`, `bench/`, and `NOTICE`.

### Coordinate era and the July 2016 LocationID switch

The TLC has published yellow taxi trip records since 2009 through its trip-record program, and the user guide describes yellow trips back to 2009 with pickup/dropoff timing, distance, fares, and location information [TLC Trip Records User Guide](https://www.nyc.gov/assets/tlc/downloads/pdf/trip_record_user_guide.pdf) (accessed 2026-11-28, confidence: High, tier: Primary). Community analyses consistently report that **original public CSV releases from 2009 through June 2016** included `pickup_longitude`, `pickup_latitude`, `dropoff_longitude`, and `dropoff_latitude`, while **July 2016 onward** replaced point coordinates with `PULocationID` / `DOLocationID` taxi-zone identifiers [toddwschneider/nyc-taxi-data](https://github.com/toddwschneider/nyc-taxi-data/) (accessed 2026-11-28, confidence: High, tier: Established); [DuckDB NYC Taxi blog](https://duckdb.org/2024/10/16/driving-csv-performance-benchmarking-duckdb-with-the-nyc-taxi-dataset) (accessed 2026-11-28, confidence: High, tier: Established); [Ravi Shekhar geospatial blog](http://shekhar.info/posts/spatial-joins-geopandas-dask.html) (accessed 2026-11-28, confidence: Medium, tier: Low). That resolves the working assumption **“Jan 2015–Jun 2016 only”** in favor of the broader range **January 2009 (yellow program start) through June 2016** for coordinate-bearing *historical* releases, with **July 2016** as the first month where zone IDs are the authoritative location fields in newly published TLC files.

The **current** TLC yellow data dictionary (March 2025 PDF) documents only `PULocationID` and `DOLocationID`, not lat/lng—reflecting today’s parquet/Open Data exports, not the retired CSV layout [Yellow Taxi Data Dictionary (PDF)](https://www.nyc.gov/assets/tlc/downloads/pdf/data_dictionary_trip_records_yellow.pdf) (accessed 2026-11-28, confidence: High, tier: Primary). NYC Open Data’s frozen **2015 Yellow Taxi Trip Data** snapshot (`2yzn-sicd`, last updated 2016) still documents `pickup_longitude` / `pickup_latitude` with TLC descriptions [2015 Yellow Taxi Trip Data metadata](https://data.cityofnewyork.us/api/views/2yzn-sicd.json) (accessed 2026-11-28, confidence: High, tier: Primary); [CityTap mirror of 2015 schema](https://citytap-web-citytap-prod.codenow.nyc/datasets/2yzn-sicd) (accessed 2026-11-28, confidence: Medium, tier: Established).

**Critical 2022+ parquet caveat (verified on a downloaded file):** TLC’s CloudFront parquet files **no longer ship coordinates even for pre-2016 months**. Inspecting `yellow_tripdata_2015-01.parquet` (downloaded 2026-11-28) shows columns `PULocationID` / `DOLocationID` only—no lat/lng—matching DuckDB’s report that TLC re-published history in a standardized, zone-only parquet schema [DuckDB NYC Taxi blog](https://duckdb.org/2024/10/16/driving-csv-performance-benchmarking-duckdb-with-the-nyc-taxi-dataset) (accessed 2026-11-28, confidence: High, tier: Established). Hexfare’s fetch layer must **not** assume CloudFront parquet alone can feed H3 replay; it needs legacy CSV/Open Data exports or archived originals with coordinates.

**Pre–July 2016 yellow CSV schema (representative):** `VendorID`, `tpep_pickup_datetime`, `tpep_dropoff_datetime`, `passenger_count`, `trip_distance`, `RatecodeID`, `store_and_fwd_flag`, `pickup_longitude`, `pickup_latitude`, `dropoff_longitude`, `dropoff_latitude`, `payment_type`, `fare_amount`, `extra`, `mta_tax`, `tip_amount`, `tolls_amount`, `improvement_surcharge` (naming varies slightly by year), `total_amount` [2015 Open Data column list](https://data.cityofnewyork.us/api/views/2yzn-sicd.json) (accessed 2026-11-28, confidence: High, tier: Primary).

### Hosting, formats, and monthly file sizes

The canonical landing page is [TLC Trip Record Data](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page) (accessed 2026-11-28, confidence: High, tier: Primary), which links monthly **Parquet** files at `https://d37ci6vzurychx.cloudfront.net/trip-data/yellow_tripdata_YYYY-MM.parquet`. TLC notes a **~two-month publication lag**, six-month bulk updates for some periods, and ongoing **schema standardization across years** on that page [TLC Trip Record Data](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page) (accessed 2026-11-28, confidence: High, tier: Primary).

`curl -sI` against CloudFront on 2026-11-28 returned HTTP 200 for sampled months with `Content-Length` as follows (confidence: High, tier: Primary—direct measurement):

| Month file | Content-Length (bytes) | ~Size |
| --- | ---: | --- |
| `yellow_tripdata_2009-01.parquet` | 469,759,995 | ~448 MiB |
| `yellow_tripdata_2010-06.parquet` | 517,519,630 | ~494 MiB |
| `yellow_tripdata_2014-01.parquet` | 171,982,098 | ~164 MiB |
| `yellow_tripdata_2015-01.parquet` | 175,325,767 | ~167 MiB |
| `yellow_tripdata_2015-06.parquet` | 171,760,764 | ~164 MiB |
| `yellow_tripdata_2016-06.parquet` | 156,288,749 | ~149 MiB |
| `yellow_tripdata_2016-07.parquet` | 144,621,113 | ~138 MiB |
| `yellow_tripdata_2017-01.parquet` | 134,830,009 | ~129 MiB |

Legacy **CSV** paths on the same CloudFront host (`yellow_tripdata_YYYY-MM.csv`) returned **403** on 2026-11-28 (confidence: High, tier: Primary). The older TLC S3 prefix `s3.amazonaws.com/nyc-tlc/trip+data/` also returned **403** for `yellow_tripdata_2016-05.csv`. NYC Open Data metadata for 2015 still points at **`https://s3-us-west-2.amazonaws.com/nyctlc/yellow_tripdata_2015-01-06.csv.gz`**, which returned **HTTP 200** in a HEAD request (confidence: High, tier: Primary); a companion `yellow_tripdata_2016-06.csv.gz` on that host returned **403**, so coordinate-rich legacy files are **inconsistent across months** and may require Open Data bulk export or third-party archives.

### Data quality notes for coordinate replay

Trip-level GPS in historical yellow files is vendor-reported; TLC disclaims accuracy on the trip-record page [TLC Trip Record Data](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page) (accessed 2026-11-28, confidence: High, tier: Primary). Practitioners routinely drop **(0,0)** coordinate pairs, impossible lat/lng magnitudes, and points outside a NYC bounding box [Medium/BigQuery TLC cleaning](https://medium.com/@linniartan/nyc-taxi-data-analysis-part-1-clean-and-transform-data-in-bigquery-2cb1142c6b8b) (accessed 2026-11-28, confidence: Medium, tier: Low); [Piccoli NYU taxi data documentation](https://lab-piccoli.github.io/data/) (accessed 2026-11-28, confidence: Medium, tier: Established). For coordinate-era months, July–December 2016 rows in some mirrors carry null or junk lat/lng because collection switched to zones [Medium/BigQuery TLC cleaning](https://medium.com/@linniartan/nyc-taxi-data-analysis-part-1-clean-and-transform-data-in-bigquery-2cb1142c6b8b) (accessed 2026-11-28, confidence: Medium, tier: Low). Hexfare should filter zero coordinates and out-of-range points in `data/tlc.py` before H3 indexing.

### Concrete window: Friday 2015-01-23, 18:00–22:00 Manhattan

**Anchor evening:** Friday **23 January 2015**, **18:00–22:00** (timestamps in files are naive local times; treat as America/New_York wall clock for replay planning). This Friday has a **Madison Square Garden** anchor event: New York Knicks vs Orlando Magic, **7:30 p.m. ET** start at MSG; Basketball-Reference lists game length **2:19** (implying an approximate **21:49** end if played contiguously) [2014–15 Knicks schedule](https://www.basketball-reference.com/teams/NYK/2015_games.html) (accessed 2026-11-28, confidence: High, tier: Established).

**Manhattan bounding box** (for lat/lng counts): latitude **40.70–40.88**, longitude **-74.02–-73.93** (same rough box used in the research query).

| Metric | Value | Method | Confidence |
| --- | ---: | --- | --- |
| Pickups in window inside bbox | **109,791** | NYC Open Data Socrata `2yzn-sicd` count query | High |
| Peak pickups per minute (citywide Manhattan bbox) | **590** at **19:20** | Full scan of CloudFront `yellow_tripdata_2015-01.parquet`, 69 Manhattan `PULocationID`s | High |
| Pickups in Penn/MSG zone (ID **186**, “Penn Station/Madison Sq West”) 18:00–22:00 | **3,800** | Same parquet scan | High |
| Post-game spike zone 21:30–22:30 at zone 186 | **1,057** (peak **28**/min at **22:12**) | Same parquet scan | High |

The bbox count (109,791) and Manhattan-zone count from modern parquet (109,048) differ by **~0.7%** because the bbox includes waterfront/wedge pickups assigned to non-Manhattan zones while excluding some in-borough zone geometry edge cases—close enough for capacity planning but not identical; prefer **lat/lng bbox** for H3 replay once coordinate source is wired.

**Stadium spike scenario for `bench/`:** overlay a demand multiplier on TLC zone **186** (and optionally neighboring Midtown zones **161–164**) for **21:30–22:30** on **2015-01-23**, justified by the Knicks home game release [2014–15 Knicks schedule](https://www.basketball-reference.com/teams/NYK/2015_games.html) (accessed 2026-11-28, confidence: High, tier: Established). Observed zone-186 pickups already peak at **22:12** (28/min) vs typical pre-game MSG zone density measured on another Friday (Jan 16, 19:00–19:15: **~41** pickups in 15 minutes total in zone 186—**~2.7/min**) from the same parquet file (confidence: Medium—single baseline comparison).

### Terms, attribution, and repo policy

**TLC / City disclaimer:** Trip data “was not created by the TLC,” and “TLC makes no representations as to the accuracy of these data” on both the TLC trip-record page and Open Data descriptions [TLC Trip Record Data](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page) (accessed 2026-11-28, confidence: High, tier: Primary).

**NYC.gov website terms** govern use of City sites; lawful purposes and standard disclaimers apply [NYC.gov Terms of Use](https://www.nyc.gov/home/terms-of-use.page) (accessed 2026-11-28, confidence: High, tier: Primary). NYC Open Data portal pages link to City terms and privacy policies; many datasets are published under **CC0 1.0** dedication (public domain waiver) per Creative Commons [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) (accessed 2026-11-28, confidence: High, tier: Primary). The 2015 TLC dataset metadata lists attribution **“Taxi and Limousine Commission (TLC)”** and provenance **official** without a machine-readable `licenseId` in the Socrata API [2015 dataset metadata](https://data.cityofnewyork.us/api/views/2yzn-sicd.json) (accessed 2026-11-28, confidence: Medium, tier: Primary). No sources found for a TLC-specific prohibition on redistribution of **aggregated or derived** trip statistics; standard practice is to retain attribution and disclaimers.

**Proposed `NOTICE` sentence (Hexfare):**

> Trip demand replay data is derived from the NYC Taxi & Limousine Commission (TLC) Trip Record Data (https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page) and NYC Open Data (https://opendata.cityofnewyork.us/). The trip data was not created by the TLC, and the TLC makes no representations as to the accuracy of these data.

**Ship sample vs fetch script:** **Prefer a fetch script only** in the public MIT repo: full months are large (≈150–175 MiB parquet per month; historical CSVs were multi‑GB per month) and coordinate-bearing artifacts are easier to obtain reproducibly from Open Data/TLC URLs than to vendor in git. A **small derived benchmark slice** (e.g., a few thousand pickup tuples: timestamp, rounded lat/lng or H3 index, no vehicle identifiers) is likely acceptable under NYC Open Data Terms of Use (licence not confirmed as CC0; coordinator check 2026-11-28) with the notice above, but carries **staleness risk** if TLC corrections occur—confidence **Medium** pending legal review, tier mix Primary/Low. **Do not** commit medallion/driver hashes (not present in current yellow public feeds).

### Privacy: 2014 medallion de-anonymisation

A separate 2013 FOIL release hashed **medallion** and **hack license** numbers with MD5; Vijay Pandurangan showed the small identifier space allowed full reversal and driver linkage [On Taxis and Rainbows](https://www.vijayp.ca/articles/blog/2014-06-21_on-taxis-and-rainbows--f6bc289679a1.html) (accessed 2026-11-28, confidence: High, tier: Established); [Ars Technica](https://arstechnica.com/tech-policy/2014/06/poorly-anonymized-logs-reveal-nyc-cab-drivers-detailed-whereabouts/) (accessed 2026-11-28, confidence: High, tier: Established). **Current** TLC yellow trip parquet and Open Data yellow records used here **do not** expose those hashed driver/medallion fields; privacy risk for Hexfare is mainly **spatiotemporal traceability of coordinates**, mitigated by TLC’s 2016 switch to taxi zones in public files and by Hexfare filtering—**not** the 2014 hash incident, which is relevant only if handling legacy FOIL dumps.

---

### Per-source table

| Source | What it provides | Idea / use | Terms (verified) | Where in Hexfare |
| --- | --- | --- | --- | --- |
| [TLC Trip Record Data](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page) | Monthly parquet URLs, dictionaries, zone files | Primary download manifest | TLC disclaimer; NYC.gov terms | `data/tlc.py`, `NOTICE`, `README` |
| CloudFront `d37ci6vzurychx.cloudfront.net/trip-data/` | Zone-only parquet, all years | Checksums, monthly sync | Same as TLC page | `data/tlc.py` |
| [NYC Open Data 2015 Yellow Taxi (`2yzn-sicd`)](https://data.cityofnewyork.us/Transportation/2015-Yellow-Taxi-Trip-Data/2yzn-sicd) | Frozen 2015 rows with **lat/lng** | Coordinate replay API/export | TLC attribution; CC0-style City open data | `data/tlc.py`, `sim/world.py` |
| [NYC Open Data 2016 Yellow Taxi (`uacg-pexx`)](https://data.cityofnewyork.us/Transportation/2016-Yellow-Taxi-Trip-Data/uacg-pexx) | 2016 rows; schema lists lat/lng **and** zone IDs | Last coordinate year candidate | Same | `data/tlc.py` |
| [Taxi zone lookup CSV](https://d37ci6vzurychx.cloudfront.net/misc/taxi+_zone_lookup.csv) | `LocationID` → borough/zone | Spike zones, Manhattan filter | TLC open data | `bench/`, `data/tlc.py` |
| [TLC User Guide PDF](https://www.nyc.gov/assets/tlc/downloads/pdf/trip_record_user_guide.pdf) | Program history since 2009 | Date-range citations | TLC | `README` |
| [2014 medallion deanonymization writeups](https://www.vijayp.ca/articles/blog/2014-06-21_on-taxis-and-rainbows--f6bc289679a1.html) | Hash reversal lesson | Privacy rationale in docs | N/A (incident report) | `README`, `NOTICE` |
| [Knicks 2014–15 schedule](https://www.basketball-reference.com/teams/NYK/2015_games.html) | MSG event anchor 2015-01-23 | Stadium spike scenario | Basketball-Reference terms | `bench/` |

---

### Recommendations

1. **Default coordinate source for replay:** NYC Open Data **`2yzn-sicd`** (2015) or filtered rows from **`uacg-pexx`** (2016 through June) via export/API—not CloudFront parquet alone.
2. **Operational checksum month file (zone schema, current TLC distribution):** `https://d37ci6vzurychx.cloudfront.net/trip-data/yellow_tripdata_2015-01.parquet` — **175,325,767** bytes; **SHA-256** `7edf04b129dd8e751967e6e964fe1c72e104774dba154410374284c739af1fc7` (verified 2026-11-28).
3. **Simulation window:** **2015-01-23 18:00–22:00**, Manhattan bbox **109,791** pickups; peak **590/min** at **19:20** (zone-derived peak).
4. **Spike scenario:** Knicks–Magic MSG **2015-01-23**; boost zone **186** for **21:30–22:30** (observed **1,057** pickups, peak **28/min** at **22:12** in zone).
5. **`NOTICE` text:** use the proposed sentence in the Terms section above.
6. **Repo policy:** **fetch script only** for full months; optional tiny H3-rounded benchmark CSV committed with `NOTICE`.

### Risks

1. **CloudFront parquet lacks lat/lng for all historical months** after TLC’s ~2022 republication—silent breakage if `data/tlc.py` only pulls parquet.
2. **Legacy CSV mirrors are fragmented** (403 on many months); reproducibility depends on Open Data exports or archives.
3. **GPS noise and (0,0) coordinates** can skew H3 demand unless filtered.
4. **Open Data API latency/timeouts** on full-month aggregates (bbox count took ~68s; longer queries can exceed client timeouts).

### Conflicts and Gaps

**Sources disagree on what “the TLC dataset” contains today:** [DuckDB NYC Taxi blog](https://duckdb.org/2024/10/16/driving-csv-performance-benchmarking-duckdb-with-the-nyc-taxi-dataset) (accessed 2026-11-28, confidence: High, tier: Established) and this study’s parquet inspection align that **current TLC parquet history is zone-only**. [NYC Open Data 2016 schema metadata](https://data.cityofnewyork.us/api/views/uacg-pexx.json) (accessed 2026-11-28, confidence: High, tier: Primary) still **lists** `pickup_longitude` / `pickup_latitude` alongside `pulocationid`—likely a merged longitudinal export, not equivalent to CloudFront parquet. **Using the conservative figure:** treat **CloudFront parquet as zone-only** and **Open Data year bundles as the coordinate path** unless a file-level schema probe shows otherwise.

**Gaps:** No sources found for a still-public **per-month** TLC CSV URL for **June 2016** with coordinates (`nyctlc` June 2016 gzip returned 403). No sources found for TLC’s **“Working With PARQUET Format”** PDF at the linked path (404 on 2026-11-28). Tax-lawyer-grade confirmation of committing derived samples was not found—recommendation is **Medium** confidence.