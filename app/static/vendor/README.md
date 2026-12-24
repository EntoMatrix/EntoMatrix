# Bundled browser libraries

Unmodified files from the npm packages, served from `/static/vendor` by
`app/ui/map_picker.py`. They are bundled so the maps start without internet:
loaded from a CDN, a page opened before the network was up had no map until a reload.
Map tiles and the place search still need internet.

| Library | Version | Licence |
|---------|---------|---------|
| [Leaflet](https://leafletjs.com) | 1.9.4 | BSD-2-Clause |
| [leaflet-control-geocoder](https://github.com/perliedman/leaflet-control-geocoder) | 2.4.0 | BSD-2-Clause |
| [Leaflet.markercluster](https://github.com/Leaflet/Leaflet.markercluster) | 1.5.3 | MIT |

To update: put the new version in a new versioned folder (so browsers do not reuse the
cached old file), change the paths in `map_picker.py`, delete the old folder.
