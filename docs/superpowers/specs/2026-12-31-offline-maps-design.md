# Detect location with offline maps

**Decided (user, 2026-12-31):** the files of `EntoMatrix/entomatrix-maps` come first, Nominatim is the fallback.
This replaces "Nominatim only" of 2026-12-24 and "Nominatim is to go" of 2026-12-29.

- Settings → General → *Detect location*: **Offline maps, otherwise Nominatim** (default) or **Nominatim only**.
- Maps are downloaded one continent at a time, checked by sha256, kept in `data/maps`; updates only on a click.
- Nominatim is asked only if no downloaded map covers the point, and the message says so. A gap in a covered
  place stays empty: one record never mixes names of two sources.
- A map that cannot be read is an error, not a reason to ask Nominatim.
- Files of a newer `format` than the app knows are refused.
- Unchanged: the address search on the map, the area search for permits.

**Approaches:** (a) a copy of the repo's `lookup.py` reading the SQLite files: chosen, standard library only.
(b) a spatial library or server: a new dependency for nothing.

**Parts:** `app/services/offline_maps.py` (download, files, lookup), `app/services/locate.py` (which source answers),
`app/ui/offline_maps_settings.py` (the card), `AppConfig.location_source`.
