# FxEmbed article renderer slice

Source: https://github.com/FxEmbed/FxEmbed
Commit: bd816334e27d7c3f6c77a27db8a85d04f29fe8de
License: MIT; complete upstream LICENSE.md retained.

article.ts is the unchanged upstream src/helpers/article.ts. utils.ts retains
the unchanged sanitizeText, truncateWithEllipsis and wrapForeignLinks exports
from src/helpers/utils.ts. constants.mjs retains the sole used TWITTER_ROOT
default value from src/constants.ts, without its process.env override. No server,
requests, proxy or environment state.

Generated article.mjs/utils.mjs strip only TypeScript syntax and adjust imports
to these isolated modules. Rebuild with Node v24.19.0 or compatible:
`node --disable-warning=ExperimentalWarning adapters/link_intake/vendor/x/build_renderer.mjs`.
The original TypeScript, generator and generated ESM are all retained for review.
driver.mjs is a fixed JSON boundary, not a source/artifact execution interface.
It shields source text and MARKDOWN data with collision-free, equal-UTF16-length
markers before calling upstream, then restores HTML entities. This prevents the
upstream styled-segment HTML path from interpreting user text as active markup
without shifting source style offsets or modifying the upstream module.
The wrapper receives only validated entity/link fields and projected media
metadata. Image/video src values are finite host asset IDs; source variant,
fallback and image URLs are never interpolated into upstream templates. Tweet
entity IDs are decimal status references. The host checks every output media src
again and uses generic finite missing IDs, never raw URLs, for unknown nodes.
Runtime uses no maxLength (no default Discord 10000-character cap), fullRenderer
and an asset mapping callback. Caller retains wasTruncated and completeness gates.
