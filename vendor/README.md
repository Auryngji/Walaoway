# vendor/

Third-party code, committed rather than installed.

This project has no package manager and no build step, so the one library it
cannot write itself is checked in. That is a deliberate trade: a vendored file
is a supply-chain risk you can *see*, and it keeps `git clone` sufficient to
run the app.

The cost of vendoring is that nothing tells you what version you have. This
file is that record. **Keep it accurate — a security advisory is unanswerable
without it.**

## MapLibre GL JS

|              |                                                                       |
| ------------ | --------------------------------------------------------------------- |
| Version      | **5.24.0**                                                            |
| License      | 3-Clause BSD                                                          |
| Upstream     | <https://github.com/maplibre/maplibre-gl-js>                          |
| License text | <https://github.com/maplibre/maplibre-gl-js/blob/v5.24.0/LICENSE.txt>  |
| Files        | `maplibre-gl.js`, `maplibre-gl.css`                                   |
| Modified     | No. Byte-for-byte upstream.                                           |

The version is also recorded in the `@license` header at the top of
`maplibre-gl.js`, which is the copy that survives if this file is forgotten.

### Integrity

```
45a9b07a9189ce56054c620a947ccf41e291e58c95e9b61533b740aaa65ee5cb  maplibre-gl.js
ab1e70d59ec40465bae7e7030da2f3ccf28133fd502e62bd598eefbadfd7a732  maplibre-gl.css
```

Verify with:

```bash
sha256sum -c <<'EOF'
45a9b07a9189ce56054c620a947ccf41e291e58c95e9b61533b740aaa65ee5cb  vendor/maplibre-gl.js
ab1e70d59ec40465bae7e7030da2f3ccf28133fd502e62bd598eefbadfd7a732  vendor/maplibre-gl.css
EOF
```

### Re-vendoring

```bash
VERSION=5.24.0   # set to the new version
curl -fL -o vendor/maplibre-gl.js \
  "https://unpkg.com/maplibre-gl@${VERSION}/dist/maplibre-gl.js"
curl -fL -o vendor/maplibre-gl.css \
  "https://unpkg.com/maplibre-gl@${VERSION}/dist/maplibre-gl.css"
sha256sum vendor/maplibre-gl.js vendor/maplibre-gl.css
```

Then update the version, the license URL and both hashes above. MapLibre
requires WebGL 2; a major-version bump is
the one upgrade here that can move the project's browser floor, so check the
upstream release notes before taking one.

## What does *not* belong here

Anything you could write in 200 lines. The bar for a new vendored file is the
same as the bar for a new dependency, because that is what it is — see the
README's Contributing section.
