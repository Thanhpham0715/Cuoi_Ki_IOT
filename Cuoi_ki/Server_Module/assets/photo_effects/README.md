# Photo effect assets

The `twemoji_hat` and `twemoji_glasses` overlays use artwork from
[Twemoji](https://github.com/jdecked/twemoji), graphics by Twitter, Inc. and
other contributors, licensed under CC BY 4.0. The original images are
[top hat](https://github.com/jdecked/twemoji/blob/main/assets/72x72/1f3a9.png)
and [sunglasses](https://github.com/jdecked/twemoji/blob/main/assets/72x72/1f576.png).
The license is in `TWEMOJI-LICENSE.txt`; the accompanying metadata controls
placement on the face.

Four additional Twemoji graphics use the same attribution and license:
[ribbon](https://github.com/jdecked/twemoji/blob/main/assets/72x72/1f380.png),
[billed cap](https://github.com/jdecked/twemoji/blob/main/assets/72x72/1f9e2.png),
[graduation cap](https://github.com/jdecked/twemoji/blob/main/assets/72x72/1f393.png),
and [crown](https://github.com/jdecked/twemoji/blob/main/assets/72x72/1f451.png).
The PNGs are unchanged. Placement, scale, and rotation are configured separately.

The original project frames `mint_duo_2`, `cream_postcard_3`,
`midnight_grid_4`, `sakura_grid_6` and `cinema_grid_8` have 2, 3, 4, 6 and 8
photo slots respectively. New color curves are implemented in
`server/image_processing.py` and need no additional model.

For a captured photo set, the Server applies each slot's selected color filter
and face overlay to a rendered copy of the high-resolution original. The raw
originals remain unchanged and the live camera preview is not modified. Overlay
and frame assets are loaded when the Server starts, so restart it after adding
or changing them.

## Folders

- `filters/`: reserved for custom color-filter assets such as `.cube` LUT files.
  The existing built-in filters are currently implemented in
  `server/image_processing.py`.
- `face_overlays/<overlay_id>/`: one folder per face sticker. Put a transparent
  RGBA PNG named `overlay.png` and a `metadata.json` in each folder.
- `frames/`: PNG photo-frame templates. The root `manifest.json` lists each
  template's canvas dimensions and photo-slot rectangles. A customer chooses
  as many photos as the selected template has slots.

The supplied `manifest.json` also lists the built-in color filters and face
overlays. Filter entries reference filters already implemented by the Server;
they are not external LUT files.

Example:

```text
photo_effects/
├── filters/
└── face_overlays/
    ├── glasses/
    │   ├── overlay.png
    │   └── metadata.json
    └── crown/
        ├── overlay.png
        └── metadata.json
```

Example `metadata.json` for a crown:

```json
{
  "id": "crown",
  "name": "Crown",
  "anchor": "forehead",
  "width_ratio": 1.15,
  "pivot": [0.5, 0.85],
  "offset": [0.0, -0.08],
  "angle_offset": 0.0
}
```

Use `"anchor": "eyes"` for glasses and `"anchor": "forehead"` for crowns or
hats. `pivot` is normalized to the PNG dimensions; `offset` is relative to the
face reference width. The Server validates the PNG and metadata at startup.

Admin supports per-slot built-in color effects and optional face overlays. It
center-crops each original to fit a slot, detects faces on the cropped image,
applies the selected color effect, and composites the sticker afterward. The
frame is layered above the processed photos. QR placement is reserved in the
manifest but QR generation and final export are not part of this milestone.

Face overlays require a MediaPipe Face Landmarker task model at
`AI/models/face_landmarker.task`. Its path, number of faces, and confidence
thresholds are configured in `Server_Module/config/config.yaml`.
