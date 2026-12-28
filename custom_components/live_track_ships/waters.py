"""Well-known stretches of water, offered in the setup dialog: centre and radius filled in, both editable.

Plain geography, from several parts of the world. The dialog and this file say nothing about why someone might
choose one, and nothing is stored about it: the entry is an ordinary area like any other.

! No Home Assistant import.
"""

from __future__ import annotations

# key (the dialog's option, translated under selector.known_waters): (latitude, longitude, radius in km)
KNOWN_WATERS: dict[str, tuple[float, float, float]] = {
    "dover_strait": (51.0, 1.5, 60.0),
    "florida_straits": (24.5, -79.1, 430.0),
    "mona_passage": (18.5, -67.25, 265.0),
    "new_york_harbor": (40.6, -74.0, 50.0),
    "oresund": (55.8, 12.7, 60.0),
    "oslofjord": (59.4, 10.6, 70.0),
    "puget_sound": (47.9, -122.6, 90.0),
    "san_francisco_bay": (37.8, -122.5, 50.0),
    "southern_california": (33.4, -119.25, 245.0),
    "sydney": (-33.85, 151.3, 60.0),
    "windward_passage": (21.25, -73.0, 325.0),
    "yucatan_channel": (24.5, -84.4, 430.0),
}
