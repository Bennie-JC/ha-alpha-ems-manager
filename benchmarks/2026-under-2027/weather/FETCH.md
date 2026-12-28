# KNMI hourly weather for the modelled period: fetch record

Public data, not household data. The CSV itself is not committed (see
`.gitignore`); this record plus the sha256 is enough to check a re-fetch.

- Source: KNMI daggegevens, `POST https://www.daggegevens.knmi.nl/klimatologie/uurgegevens`
  with `start=2025123123&end=2026122724&stns=260&vars=T:Q` (station 260 De Bilt).
- Licence: KNMI open data (CC BY 4.0).
- Command (repository root):
  `python benchmarks/2026-under-2027/scripts/model_gap.py fetch --out /scratch/gap/knmi_260.csv`
- Fetched: 2026-12-27T19:19:44Z
- Result: 8640 rows, 2025-12-31T00:00:00Z to 2026-12-25T23:00:00Z (KNMI had nothing
  later at fetch time; it also returns the whole first day).
- CSV sha256 (`timestamp_utc,temp_c,radiation_jcm2`, T in C, Q in J/cm2):
  `0d13fc0247dfdfc1a085fffff9f1904fb5c2d50bd6388d8625ea480d2025fb2b`
