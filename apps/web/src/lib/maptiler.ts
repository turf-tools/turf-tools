import type { StyleSpecification } from "maplibre-gl";

import darkStyle from "./map-styles/dark.json";
import lightStyle from "./map-styles/light.json";

// MapTiler key handling. The key lives in VITE_MAPTILER_KEY (gitignored .env),
// and is inlined into the JS bundle at build time. Sign up at maptiler.com and
// add your key to apps/web/.env.
//
// The basemap styles are committed in map-styles/ with the key stripped, so
// every build looks the same whatever key it uses: they reference only
// MapTiler's shared tiles, fonts, and sprites, which any key can load. Each
// file's `id` is its style in the project's MapTiler account. After editing
// one there, re-export it (same for dark.json):
//
//   ID=$(jq -r .id light.json)
//   curl -s "https://api.maptiler.com/maps/$ID/style.json?key=$KEY" \
//     | sed -E 's/\?key=[^"&]+//g' | jq . > light.json
const MAPTILER_KEY = import.meta.env.VITE_MAPTILER_KEY ?? "";

function withKey(style: StyleSpecification): StyleSpecification {
  const keyed = (url: string) =>
    url.startsWith("https://api.maptiler.com/") ? `${url}?key=${MAPTILER_KEY}` : url;
  return {
    ...style,
    glyphs: style.glyphs && keyed(style.glyphs),
    sources: Object.fromEntries(
      Object.entries(style.sources).map(([id, source]) => [
        id,
        "url" in source && source.url ? { ...source, url: keyed(source.url) } : source,
      ]),
    ),
  };
}

// Built once: react-map-gl calls setStyle whenever the style object changes identity.
const LIGHT_STYLE = withKey(lightStyle as unknown as StyleSpecification);
const DARK_STYLE = withKey(darkStyle as unknown as StyleSpecification);

export function getMaptilerStyle(isDark: boolean): StyleSpecification {
  return isDark ? DARK_STYLE : LIGHT_STYLE;
}

// OpenMapTiles vector tile source. Used for label overlays (roads, places,
// house numbers) on top of the basemap.
export const MAPTILER_OPENMAPTILES_TILEJSON_URL = `https://api.maptiler.com/tiles/v3-openmaptiles/tiles.json?key=${MAPTILER_KEY}`;

export function isMaptilerKeyConfigured(): boolean {
  return MAPTILER_KEY.length > 0;
}
